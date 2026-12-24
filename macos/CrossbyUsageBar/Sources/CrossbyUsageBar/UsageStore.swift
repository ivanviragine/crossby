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

    nonisolated static let cacheURL: URL = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent(".crossby", isDirectory: true)
        .appendingPathComponent("usage-cache.json", isDirectory: false)

    nonisolated(unsafe) private var timer: Timer?
    nonisolated(unsafe) private var wakeObserver: NSObjectProtocol?
    private var rawCacheData: Data?
    private var copyResetTask: Task<Void, Never>?

    var onChange: (() -> Void)?

    var menuBarItems: [MenuBarItem] {
        readings.compactMap { reading in
            guard let peak = reading.peakPercent else { return nil }
            return MenuBarItem(toolId: reading.tool, percent: peak)
        }
    }

    var activeReadings: [UsageReading] {
        readings.filter(\.hasActiveCard)
    }

    var inactiveReadings: [UsageReading] {
        readings.filter { !$0.hasActiveCard }
    }

    init(autoStart: Bool = true) {
        self.launchAtLogin = Self.readLaunchAtLoginState()
        loadCache()
        if autoStart {
            start()
        }
    }

    deinit {
        timer?.invalidate()
        if let wakeObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(wakeObserver)
        }
        copyResetTask?.cancel()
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
        self.readings = UsageReading.sorted(payload.readings)
        self.lastUpdated = DateParsing.parseISO8601(payload.fetchedAt)
        self.rawCacheData = data
        self.isUsingCache = true
        onChange?()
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
                let sorted = UsageReading.sorted(result.readings)
                let hasWindows = sorted.contains { !$0.windows.isEmpty }
                if result.exitCode == 0 || hasWindows || self.readings.isEmpty {
                    self.readings = sorted
                    self.lastUpdated = result.fetchedAt
                    self.isUsingCache = false
                    self.lastError = result.exitCode == 0 ? nil : "No active quota readings returned"
                    if result.exitCode == 0 {
                        if let cached = Self.writeCacheAtomically(
                            readings: result.readings,
                            fetchedAt: result.fetchedAt
                        ) {
                            self.rawCacheData = cached
                        }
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
        if let rawCacheData, let str = String(data: rawCacheData, encoding: .utf8) {
            text = str
        } else {
            let payload = UsageCachePayload(
                fetchedAt: lastUpdated.map(DateParsing.formatISO8601),
                readings: readings
            )
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
            let encoded = (try? encoder.encode(payload)) ?? Data("{}".utf8)
            text = String(data: encoded, encoding: .utf8) ?? "{}"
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
        fetchedAt: Date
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
            readings: readings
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
