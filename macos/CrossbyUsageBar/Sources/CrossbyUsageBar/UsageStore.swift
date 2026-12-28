import AppKit
import Darwin
import Foundation
import ServiceManagement

enum UsageFetchError: LocalizedError, Sendable {
    case binaryNotFound
    case timedOut(seconds: Int)
    case emptyOutput(exitCode: Int32, stderr: String)
    case invalidJSON
    case launchFailed(String)

    var errorDescription: String? {
        switch self {
        case .binaryNotFound:
            return "crossby CLI not found"
        case .timedOut(let seconds):
            return "Timed out after \(seconds)s"
        case .emptyOutput(let exitCode, let stderr):
            let tail = stderr
                .split(whereSeparator: \.isNewline)
                .last
                .map(String.init)
            return tail ?? "crossby exited with status \(exitCode)"
        case .invalidJSON:
            return "Invalid JSON from crossby usage"
        case .launchFailed(let message):
            return message
        }
    }
}

struct UsageFetchResult: Sendable {
    let readings: [UsageReading]
    let fetchedAt: Date
    let rawJSON: Data
    let exitCode: Int32
}

@MainActor
final class UsageStore: ObservableObject {
    @Published private(set) var readings: [UsageReading] = []
    @Published private(set) var lastUpdated: Date?
    @Published private(set) var isRefreshing = false
    @Published private(set) var isUsingCache = false
    @Published private(set) var lastError: String?
    @Published private(set) var didCopyJSON = false
    @Published private(set) var launchAtLogin = false
    @Published private(set) var refreshInterval: TimeInterval = 300
    @Published private(set) var toolOrder: [String] = UsageReading.displayOrder
    @Published var showingDevices = false
    @Published var showingToolOrder = false

    // Relay sync & paired devices state
    @Published private(set) var relayURLString: String = ""
    @Published private(set) var isRelayConfigured = false
    @Published private(set) var isSyncingRelay = false
    @Published private(set) var lastSyncedAt: Date?
    @Published private(set) var lastSyncError: String?
    @Published private(set) var devices: [PairedDevice] = []
    @Published private(set) var activePairing: PairingTicket?
    @Published private(set) var pairingError: String?

    private static let relayURLDefaultsKey = "crossby.relay.baseURL"
    private static let toolOrderDefaultsKey = "crossby.tools.order"

    nonisolated static let cacheURL: URL = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent(".crossby", isDirectory: true)
        .appendingPathComponent("usage-cache.json", isDirectory: false)

    nonisolated(unsafe) private var timer: Timer?
    nonisolated(unsafe) private var wakeObserver: NSObjectProtocol?
    private var rawCacheData: Data?
    private var cachedAdminToken: String?
    private var isLoadingRelayToken = false
    private var pendingRelaySync = false
    private var relayEpoch = 0
    private var copyResetTask: Task<Void, Never>?
    private var pairingPollTask: Task<Void, Never>?

    var onChange: (() -> Void)?

    var menuBarItems: [MenuBarItem] {
        readings.compactMap(\.menuBarItem)
    }

    var activeReadings: [UsageReading] {
        readings.filter(\.hasActiveCard)
    }

    var inactiveReadings: [UsageReading] {
        readings.filter { !$0.hasActiveCard }
    }

    var orderedToolIDs: [String] {
        Self.mergedOrder(toolOrder, readings: readings)
    }

    var hasCustomToolOrder: Bool {
        let current = orderedToolIDs
        let defaults = Self.mergedOrder(UsageReading.displayOrder, readings: readings)
        return current != defaults
    }

    init(autoStart: Bool = true, loadRelay: Bool = true) {
        self.launchAtLogin = Self.readLaunchAtLoginState()
        let savedOrder = UserDefaults.standard.stringArray(forKey: Self.toolOrderDefaultsKey) ?? UsageReading.displayOrder
        self.toolOrder = Self.mergedOrder(savedOrder, readings: [])
        loadCache()
        if autoStart {
            start()
        }
        // Read Keychain off init so a pending macOS Keychain dialog can never freeze startup or local refreshes.
        if loadRelay {
            loadRelayConfigNonBlocking()
        }
    }

    deinit {
        timer?.invalidate()
        if let wakeObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(wakeObserver)
        }
        copyResetTask?.cancel()
        pairingPollTask?.cancel()
    }

    func start() {
        scheduleTimer()
        wakeObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor [weak self] in
                try? await Task.sleep(for: .seconds(5))
                self?.refresh()
            }
        }
        refresh()
    }

    func setRefreshInterval(_ interval: TimeInterval) {
        refreshInterval = interval
        scheduleTimer()
    }

    private func scheduleTimer() {
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: refreshInterval, repeats: true) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.refresh()
            }
        }
    }

    func loadCache() {
        guard let data = try? Data(contentsOf: Self.cacheURL) else { return }
        guard let payload = try? JSONDecoder().decode(UsageCachePayload.self, from: data) else { return }
        self.toolOrder = Self.mergedOrder(self.toolOrder, readings: payload.readings)
        self.readings = UsageReading.sorted(payload.readings, order: self.toolOrder)
        self.lastUpdated = DateParsing.parseISO8601(payload.fetchedAt)
        self.rawCacheData = data
        self.isUsingCache = true
        onChange?()
    }

    func moveTool(id: String, delta: Int) {
        var order = orderedToolIDs
        guard let idx = order.firstIndex(of: id) else { return }
        let target = idx + delta
        guard target >= 0 && target < order.count else { return }
        order.swapAt(idx, target)
        applyToolOrder(order)
    }

    func resetToolOrder() {
        applyToolOrder(Self.mergedOrder(UsageReading.displayOrder, readings: readings))
    }

    private func applyToolOrder(_ order: [String]) {
        self.toolOrder = order
        UserDefaults.standard.set(order, forKey: Self.toolOrderDefaultsKey)
        self.readings = UsageReading.sorted(self.readings, order: order)
        if let lastUpdated {
            if let updated = Self.writeCacheAtomically(
                readings: self.readings,
                fetchedAt: lastUpdated,
                toolOrder: order
            ) {
                self.rawCacheData = updated
            }
        }
        self.rawCacheData = nil // Ensure currentSnapshotData() encodes the updated tool_order.
        onChange?()
        syncRelayNow()
    }

    private static func mergedOrder(_ preferred: [String], readings: [UsageReading]) -> [String] {
        var seen = Set<String>()
        var result: [String] = []
        for id in preferred + UsageReading.displayOrder + readings.map(\.tool) {
            if !id.isEmpty && seen.insert(id).inserted {
                result.append(id)
            }
        }
        return result
    }

    func refresh() {
        guard !isRefreshing else { return }
        isRefreshing = true
        onChange?()

        Task {
            let outcome = await Task.detached(priority: .utility) {
                // Claude, Codex, and Copilot can each run two sequential 15s exchanges;
                // allow headroom for CLI startup and subprocess cleanup.
                Self.runCrossbyUsage(timeoutSeconds: 45)
            }.value

            self.isRefreshing = false
            switch outcome {
            case .success(let result):
                self.toolOrder = Self.mergedOrder(self.toolOrder, readings: result.readings)
                let sorted = UsageReading.sorted(result.readings, order: self.toolOrder)
                let hasActiveData = sorted.contains(where: \.hasActiveCard)
                let shouldPersistAndSync = result.exitCode == 0 || hasActiveData
                if shouldPersistAndSync || self.readings.isEmpty {
                    self.readings = sorted
                    self.lastUpdated = result.fetchedAt
                    self.isUsingCache = false
                    self.lastError = shouldPersistAndSync ? nil : "No active quota readings returned"
                    if shouldPersistAndSync {
                        if let cached = Self.writeCacheAtomically(
                            readings: sorted,
                            fetchedAt: result.fetchedAt,
                            toolOrder: self.toolOrder
                        ) {
                            self.rawCacheData = cached
                        }
                        self.syncRelayNow()
                    }
                } else {
                    self.isUsingCache = true
                    self.lastError = "No active quota readings returned"
                }
            case .failure(let error):
                if !self.readings.isEmpty {
                    self.isUsingCache = true
                }
                self.lastError = error.localizedDescription
            }
            self.onChange?()
        }
    }

    func copyJSON() {
        let pasteboard = NSPasteboard.general
        pasteboard.clearContents()

        let text: String
        if let encoded = currentSnapshotData(), let str = String(data: encoded, encoding: .utf8) {
            text = str
        } else {
            text = "{}"
        }
        pasteboard.setString(text, forType: .string)
        didCopyJSON = true
        copyResetTask?.cancel()
        copyResetTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(1.8))
            self?.didCopyJSON = false
        }
    }

    func revealCacheFile() {
        let url = Self.cacheURL
        if FileManager.default.fileExists(atPath: url.path) {
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } else {
            NSWorkspace.shared.open(url.deletingLastPathComponent())
        }
    }

    func setLaunchAtLogin(_ enabled: Bool) {
        let service = SMAppService.mainApp
        do {
            if enabled {
                try service.register()
            } else {
                try service.unregister()
            }
        } catch {
            // Registration requires a proper .app bundle; reflect actual status.
        }
        launchAtLogin = Self.readLaunchAtLoginState()
    }

    private static func readLaunchAtLoginState() -> Bool {
        SMAppService.mainApp.status == .enabled
    }

    // MARK: - Relay Sync & Connected Devices

    private func loadRelayConfigNonBlocking() {
        let savedURL = UserDefaults.standard.string(forKey: Self.relayURLDefaultsKey) ?? ""
        relayURLString = savedURL
        guard RelayClient.validateBaseURL(savedURL) != nil else {
            isRelayConfigured = false
            return
        }
        isRelayConfigured = true
        guard !isLoadingRelayToken, cachedAdminToken == nil else { return }
        isLoadingRelayToken = true
        Task {
            let token = await Task.detached(priority: .utility) {
                KeychainStore.readToken()
            }.value
            self.isLoadingRelayToken = false
            if let token, !token.isEmpty {
                self.cachedAdminToken = token
                self.lastSyncError = nil
                self.syncRelayNow()
            } else {
                self.lastSyncError = "Approve Keychain access or re-enter your admin token."
            }
        }
    }

    private func makeRelayClient() -> RelayClient? {
        guard let url = RelayClient.validateBaseURL(relayURLString),
              let token = cachedAdminToken,
              !token.isEmpty else {
            return nil
        }
        return RelayClient(baseURL: url, adminToken: token)
    }

    private func currentSnapshotData() -> Data? {
        guard !readings.isEmpty else { return nil }
        let payload = UsageCachePayload(
            fetchedAt: lastUpdated.map(DateParsing.formatISO8601),
            readings: UsageReading.sorted(readings, order: toolOrder),
            toolOrder: orderedToolIDs
        )
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        return try? encoder.encode(payload)
    }

    func configureRelay(urlString: String, token: String) async -> String? {
        guard let validURL = RelayClient.validateBaseURL(urlString) else {
            return RelayClientError.invalidURL.localizedDescription
        }
        let cleanToken = token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard cleanToken.count >= 16 else {
            return "Admin token must be at least 16 characters."
        }
        let client = RelayClient(baseURL: validURL, adminToken: cleanToken)
        do {
            let fetchedDevices = try await client.listDevices()
            guard KeychainStore.saveToken(cleanToken) else {
                return "Could not save admin token in macOS Keychain."
            }
            UserDefaults.standard.set(validURL.absoluteString, forKey: Self.relayURLDefaultsKey)
            relayURLString = validURL.absoluteString
            cachedAdminToken = cleanToken
            relayEpoch += 1
            pendingRelaySync = false
            isSyncingRelay = false
            isRelayConfigured = true
            devices = fetchedDevices
            lastSyncError = nil
            syncRelayNow()
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func disconnectRelay() {
        clearPairingTicket()
        KeychainStore.deleteToken()
        UserDefaults.standard.removeObject(forKey: Self.relayURLDefaultsKey)
        relayURLString = ""
        cachedAdminToken = nil
        relayEpoch += 1
        pendingRelaySync = false
        isSyncingRelay = false
        isRelayConfigured = false
        lastSyncedAt = nil
        lastSyncError = nil
        devices = []
    }

    func syncRelayNow() {
        guard isRelayConfigured else { return }
        if cachedAdminToken == nil {
            pendingRelaySync = true
            loadRelayConfigNonBlocking()
            return
        }
        if isSyncingRelay {
            pendingRelaySync = true
            return
        }
        guard let client = makeRelayClient(), let payload = currentSnapshotData() else {
            return
        }
        pendingRelaySync = false
        isSyncingRelay = true
        let epoch = relayEpoch
        Task {
            do {
                try await client.pushSnapshot(payload: payload)
                guard self.relayEpoch == epoch else { return }
                self.lastSyncedAt = Date()
                self.lastSyncError = nil
            } catch {
                guard self.relayEpoch == epoch else { return }
                self.lastSyncError = error.localizedDescription
            }
            self.isSyncingRelay = false
            if self.pendingRelaySync {
                self.pendingRelaySync = false
                self.syncRelayNow()
            }
        }
    }

    func refreshDevices() {
        guard let client = makeRelayClient() else { return }
        Task {
            do {
                self.devices = try await client.listDevices()
                self.pairingError = nil
            } catch {
                self.pairingError = error.localizedDescription
            }
        }
    }

    func createPairingTicket() {
        guard let client = makeRelayClient() else { return }
        let knownCount = devices.count
        pairingError = nil
        Task {
            do {
                let ticket = try await client.createPairingTicket()
                self.activePairing = ticket
                self.startPairingPoll(previousDeviceIDs: Set(self.devices.map(\.id)), previousCount: knownCount)
            } catch {
                self.pairingError = error.localizedDescription
            }
        }
    }

    func clearPairingTicket() {
        pairingPollTask?.cancel()
        pairingPollTask = nil
        activePairing = nil
        pairingError = nil
    }

    private func startPairingPoll(previousDeviceIDs: Set<String>, previousCount: Int) {
        pairingPollTask?.cancel()
        pairingPollTask = Task { [weak self] in
            for _ in 0..<100 {
                try? await Task.sleep(for: .seconds(3))
                guard !Task.isCancelled, let self, let client = self.makeRelayClient(), let ticket = self.activePairing else {
                    return
                }
                if let exp = ticket.expirationDate, exp <= Date() {
                    return
                }
                if let updated = try? await client.listDevices() {
                    self.devices = updated
                    let hasNewDevice = updated.count > previousCount || updated.contains { !previousDeviceIDs.contains($0.id) }
                    if hasNewDevice {
                        self.activePairing = nil
                        return
                    }
                }
            }
        }
    }

    func revokeDevice(id: String) {
        guard let client = makeRelayClient() else { return }
        Task {
            do {
                try await client.revokeDevice(id: id)
                self.devices.removeAll { $0.id == id }
                self.pairingError = nil
            } catch {
                self.pairingError = error.localizedDescription
            }
        }
    }

    // MARK: - Subprocess Runner

    nonisolated private static func buildEnvironment() -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        let home = env["HOME"] ?? FileManager.default.homeDirectoryForCurrentUser.path
        let preferred = [
            "\(home)/.local/bin",
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
            "/usr/sbin",
            "/sbin",
        ]
        let existing = (env["PATH"] ?? "")
            .split(separator: ":")
            .map(String.init)
            .filter { !$0.isEmpty }
        var seen = Set<String>()
        var combined: [String] = []
        for entry in preferred + existing where seen.insert(entry).inserted {
            combined.append(entry)
        }
        env["PATH"] = combined.joined(separator: ":")
        env["NO_COLOR"] = "1"
        return env
    }

    nonisolated private static func findBinary(named name: String, pathEnv: String) -> URL? {
        let fm = FileManager.default
        for dir in pathEnv.split(separator: ":").map(String.init) {
            let candidate = "\(dir)/\(name)"
            if fm.isExecutableFile(atPath: candidate) {
                return URL(fileURLWithPath: candidate)
            }
        }
        return nil
    }

    nonisolated private static func runCrossbyUsage(
        timeoutSeconds: Int
    ) -> Result<UsageFetchResult, UsageFetchError> {
        let env = buildEnvironment()
        guard let binaryURL = findBinary(named: "crossby", pathEnv: env["PATH"] ?? "") else {
            return .failure(.binaryNotFound)
        }

        let process = Process()
        process.executableURL = binaryURL
        process.arguments = ["usage", "--json"]
        process.environment = env
        process.standardInput = FileHandle.nullDevice

        let stdoutPipe = Pipe()
        let stderrPipe = Pipe()
        process.standardOutput = stdoutPipe
        process.standardError = stderrPipe

        let group = DispatchGroup()
        final class DataBox: @unchecked Sendable {
            var data = Data()
        }
        let stdoutBox = DataBox()
        let stderrBox = DataBox()

        do {
            try process.run()
        } catch {
            return .failure(.launchFailed(error.localizedDescription))
        }

        // Drain stdout and stderr concurrently so large JSON replies never deadlock.
        group.enter()
        DispatchQueue.global(qos: .utility).async {
            stdoutBox.data = stdoutPipe.fileHandleForReading.readDataToEndOfFile()
            group.leave()
        }
        group.enter()
        DispatchQueue.global(qos: .utility).async {
            stderrBox.data = stderrPipe.fileHandleForReading.readDataToEndOfFile()
            group.leave()
        }

        let exitSemaphore = DispatchSemaphore(value: 0)
        process.terminationHandler = { _ in
            exitSemaphore.signal()
        }

        if exitSemaphore.wait(timeout: .now() + .seconds(timeoutSeconds)) == .timedOut {
            process.terminate()
            if exitSemaphore.wait(timeout: .now() + .seconds(2)) == .timedOut {
                kill(process.processIdentifier, SIGKILL)
            }
            group.wait()
            return .failure(.timedOut(seconds: timeoutSeconds))
        }

        group.wait()
        let outData = stdoutBox.data
        let errText = String(data: stderrBox.data, encoding: .utf8) ?? ""

        if outData.trimmingWhitespace().isEmpty {
            return .failure(.emptyOutput(exitCode: process.terminationStatus, stderr: errText))
        }

        guard let decoded = try? JSONDecoder().decode([UsageReading].self, from: outData) else {
            return .failure(.invalidJSON)
        }

        return .success(
            UsageFetchResult(
                readings: decoded,
                fetchedAt: Date(),
                rawJSON: outData,
                exitCode: process.terminationStatus
            )
        )
    }

    // MARK: - Atomic 0600 Cache Write

    nonisolated private static func writeCacheAtomically(
        readings: [UsageReading],
        fetchedAt: Date,
        toolOrder: [String]? = nil
    ) -> Data? {
        let fm = FileManager.default
        let dirURL = cacheURL.deletingLastPathComponent()
        do {
            try fm.createDirectory(at: dirURL, withIntermediateDirectories: true)
        } catch {
            return nil
        }

        let payload = UsageCachePayload(
            fetchedAt: DateParsing.formatISO8601(fetchedAt),
            readings: readings,
            toolOrder: toolOrder
        )
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        guard let data = try? encoder.encode(payload) else { return nil }

        let tempURL = dirURL.appendingPathComponent(".usage-cache-\(UUID().uuidString).tmp")
        let tempPath = tempURL.path
        let fd = tempPath.withCString { cPath in
            open(cPath, O_WRONLY | O_CREAT | O_EXCL, S_IRUSR | S_IWUSR)
        }
        guard fd >= 0 else { return nil }

        let writeSucceeded: Bool = data.withUnsafeBytes { rawBuffer in
            guard let base = rawBuffer.baseAddress else { return true }
            var total = 0
            while total < rawBuffer.count {
                let written = write(fd, base.advanced(by: total), rawBuffer.count - total)
                if written <= 0 {
                    return false
                }
                total += written
            }
            return true
        }
        let closeStatus = close(fd)

        guard writeSucceeded && closeStatus == 0 else {
            try? fm.removeItem(at: tempURL)
            return nil
        }

        let renameResult = tempPath.withCString { src in
            cacheURL.path.withCString { dst in
                rename(src, dst)
            }
        }
        if renameResult != 0 {
            try? fm.removeItem(at: tempURL)
            return nil
        }
        return data
    }
}

private extension Data {
    func trimmingWhitespace() -> Data {
        guard let str = String(data: self, encoding: .utf8) else { return self }
        return Data(str.trimmingCharacters(in: .whitespacesAndNewlines).utf8)
    }
}
