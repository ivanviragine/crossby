import Foundation

enum DateParsing {
    static func parseISO8601(_ raw: String?) -> Date? {
        guard let raw, !raw.isEmpty else { return nil }
        let withFractional = ISO8601DateFormatter()
        withFractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = withFractional.date(from: raw) {
            return date
        }
        let standard = ISO8601DateFormatter()
        standard.formatOptions = [.withInternetDateTime]
        return standard.date(from: raw)
    }

    static func formatISO8601(_ date: Date) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.string(from: date)
    }

    static func relativeFuture(to target: Date, from now: Date) -> String {
        let seconds = target.timeIntervalSince(now)
        if seconds <= 0 {
            return "resetting"
        }
        let totalMinutes = Int(seconds / 60)
        if totalMinutes < 1 {
            return "<1m"
        }
        let totalHours = totalMinutes / 60
        let minutes = totalMinutes % 60
        let days = totalHours / 24
        let hours = totalHours % 24
        if days > 0 {
            return hours > 0 ? "in \(days)d \(hours)h" : "in \(days)d"
        }
        if totalHours > 0 {
            return minutes > 0 ? "in \(totalHours)h \(minutes)m" : "in \(totalHours)h"
        }
        return "in \(minutes)m"
    }

    static func relativeAge(of timestamp: Date, from now: Date) -> String {
        let seconds = max(0, Int(now.timeIntervalSince(timestamp)))
        if seconds < 60 {
            return "just now"
        }
        let minutes = seconds / 60
        if minutes < 60 {
            return "\(minutes)m ago"
        }
        let hours = minutes / 60
        let remMinutes = minutes % 60
        if hours < 24 {
            return remMinutes > 0 ? "\(hours)h \(remMinutes)m ago" : "\(hours)h ago"
        }
        return "\(hours / 24)d ago"
    }
}

/// Decodes Crossby numeric/Decimal fields that may arrive as JSON numbers or decimal strings.
struct JSONDecimal: Codable, Sendable, Equatable {
    let value: Decimal

    init(_ value: Decimal) {
        self.value = value
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if let intVal = try? container.decode(Int64.self) {
            self.value = Decimal(intVal)
        } else if let strVal = try? container.decode(String.self),
                  let parsed = Decimal(string: strVal, locale: Locale(identifier: "en_US_POSIX")) {
            self.value = parsed
        } else if let dblVal = try? container.decode(Double.self) {
            self.value = Decimal(dblVal)
        } else {
            throw DecodingError.dataCorruptedError(
                in: container,
                debugDescription: "Expected number or decimal string."
            )
        }
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode(NSDecimalNumber(decimal: value).stringValue)
    }

    var doubleValue: Double {
        NSDecimalNumber(decimal: value).doubleValue
    }

    var formatted: String {
        let number = NSDecimalNumber(decimal: value)
        let formatter = NumberFormatter()
        formatter.numberStyle = .decimal
        formatter.locale = Locale(identifier: "en_US")
        formatter.usesGroupingSeparator = true
        let isWhole = value == Decimal(Int64(number.doubleValue.rounded(.towardZero)))
            && number.doubleValue.rounded(.towardZero) == number.doubleValue
        formatter.maximumFractionDigits = isWhole ? 0 : 2
        formatter.minimumFractionDigits = 0
        return formatter.string(from: number) ?? number.stringValue
    }
}

struct QuotaWindow: Codable, Sendable, Equatable, Identifiable {
    let name: String
    let period: String?
    let windowMinutes: Int?
    let usedPercent: Double?
    let used: JSONDecimal?
    let limit: JSONDecimal?
    let unit: String?
    let unlimited: Bool
    let resetsAt: String?
    let resetLabel: String?
    let poolId: String?
    let windowId: String?
    let models: [String]
    let plan: String?

    enum CodingKeys: String, CodingKey {
        case name
        case period
        case windowMinutes = "window_minutes"
        case usedPercent = "used_percent"
        case used
        case limit
        case unit
        case unlimited
        case resetsAt = "resets_at"
        case resetLabel = "reset_label"
        case poolId = "pool_id"
        case windowId = "window_id"
        case models
        case plan
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.name = try container.decode(String.self, forKey: .name)
        self.period = try container.decodeIfPresent(String.self, forKey: .period)
        self.windowMinutes = try container.decodeIfPresent(Int.self, forKey: .windowMinutes)
        self.usedPercent = try container.decodeIfPresent(Double.self, forKey: .usedPercent)
        self.used = try container.decodeIfPresent(JSONDecimal.self, forKey: .used)
        self.limit = try container.decodeIfPresent(JSONDecimal.self, forKey: .limit)
        self.unit = try container.decodeIfPresent(String.self, forKey: .unit)
        self.unlimited = try container.decodeIfPresent(Bool.self, forKey: .unlimited) ?? false
        self.resetsAt = try container.decodeIfPresent(String.self, forKey: .resetsAt)
        self.resetLabel = try container.decodeIfPresent(String.self, forKey: .resetLabel)
        self.poolId = try container.decodeIfPresent(String.self, forKey: .poolId)
        self.windowId = try container.decodeIfPresent(String.self, forKey: .windowId)
        self.models = try container.decodeIfPresent([String].self, forKey: .models) ?? []
        self.plan = try container.decodeIfPresent(String.self, forKey: .plan)
    }

    var id: String {
        [poolId ?? name, windowId ?? period ?? name, name].joined(separator: "|")
    }

    var effectivePercent: Double? {
        if let usedPercent, usedPercent.isFinite {
            return usedPercent
        }
        if let used, let limit, limit.doubleValue > 0 {
            return (used.doubleValue / limit.doubleValue) * 100.0
        }
        return nil
    }

    var isShortWindow: Bool {
        if let windowMinutes, windowMinutes > 0 {
            return windowMinutes <= 1440
        }
        let lowerPeriod = (period ?? "").lowercased()
        if lowerPeriod == "5 hours" || lowerPeriod == "5h" || lowerPeriod == "session" || lowerPeriod == "daily" {
            return true
        }
        return name.lowercased().contains("session")
    }

    var isOverallWindow: Bool {
        if let windowMinutes, windowMinutes > 0 {
            return windowMinutes > 1440
        }
        let lowerPeriod = (period ?? "").lowercased()
        if lowerPeriod == "7 days" || lowerPeriod == "weekly" || lowerPeriod == "monthly" {
            return true
        }
        let lowerName = name.lowercased()
        return lowerName.contains("week") || lowerName.contains("month")
    }

    var periodBadge: String? {
        if let windowMinutes, windowMinutes > 0 {
            if windowMinutes % 1440 == 0 {
                return "\(windowMinutes / 1440)d"
            }
            if windowMinutes % 60 == 0 {
                return "\(windowMinutes / 60)h"
            }
            return "\(windowMinutes)m"
        }
        guard let period, !period.isEmpty else { return nil }
        switch period.lowercased() {
        case "5 hours", "5h": return "5h"
        case "7 days", "weekly": return "7d"
        case "monthly": return "mo"
        default: return period.lowercased()
        }
    }

    func displayLabel(forTool tool: String, sharedPlan: String? = nil) -> String {
        let lower = name.lowercased()
        if lower.hasPrefix("current session") {
            return "Session"
        }
        if lower.hasPrefix("current week") {
            return lower.contains("all models") ? "Week" : name.replacingOccurrences(of: "Current week ", with: "")
        }
        if lower == "claude and gpt models" {
            return "Claude / GPT"
        }
        if lower == "gemini models" {
            return "Gemini"
        }
        if lower == "codex" || (tool == "grok" && sharedPlan != nil && lower == sharedPlan!.lowercased()) {
            return "Included"
        }
        if tool == "copilot" {
            return name.prefix(1).uppercased() + name.dropFirst()
        }
        return name
    }

    var resetDate: Date? {
        DateParsing.parseISO8601(resetsAt)
    }

    func resetText(from now: Date) -> String? {
        if let date = resetDate {
            return DateParsing.relativeFuture(to: date, from: now)
        }
        if let resetLabel, !resetLabel.isEmpty {
            return resetLabel
        }
        return nil
    }

    var unitDisplay: String {
        switch unit {
        case "ai_credits": return "AI credits"
        case "credits": return "credits"
        case "requests": return "requests"
        case "usd": return "USD"
        case let value?: return value
        case nil: return ""
        }
    }

    var detailText: String? {
        guard let used else { return nil }
        let suffix = unitDisplay.isEmpty ? "" : " \(unitDisplay)"
        if let limit {
            return "\(used.formatted) / \(limit.formatted)\(suffix)"
        }
        if unlimited {
            return "\(used.formatted)\(suffix) used · unlimited"
        }
        return "\(used.formatted)\(suffix) used"
    }
}

struct QuotaSpend: Codable, Sendable, Equatable, Identifiable {
    let source: String
    let usedCents: Int
    let mode: String?

    enum CodingKeys: String, CodingKey {
        case source
        case usedCents = "used_cents"
        case mode
    }

    var id: String {
        "\(source)|\(mode ?? "")"
    }

    var formattedAmount: String {
        let dollars = Double(usedCents) / 100.0
        return String(format: "$%.2f", dollars)
    }
}

struct UsageReading: Codable, Sendable, Equatable, Identifiable {
    let tool: String
    let source: String
    let status: String
    let observedAt: String?
    let plan: String?
    let windows: [QuotaWindow]
    let paidUsage: [QuotaSpend]

    enum CodingKeys: String, CodingKey {
        case tool
        case source
        case status
        case observedAt = "observed_at"
        case plan
        case windows
        case paidUsage = "paid_usage"
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.tool = try container.decode(String.self, forKey: .tool)
        self.source = try container.decodeIfPresent(String.self, forKey: .source) ?? ""
        self.status = try container.decodeIfPresent(String.self, forKey: .status) ?? "unavailable"
        self.observedAt = try container.decodeIfPresent(String.self, forKey: .observedAt)
        self.plan = try container.decodeIfPresent(String.self, forKey: .plan)
        self.windows = try container.decodeIfPresent([QuotaWindow].self, forKey: .windows) ?? []
        self.paidUsage = try container.decodeIfPresent([QuotaSpend].self, forKey: .paidUsage) ?? []
    }

    var id: String { tool }

    static let displayOrder = ["claude", "codex", "copilot", "antigravity-cli", "grok", "cursor"]

    static func displayName(for toolId: String) -> String {
        switch toolId {
        case "claude": return "Claude Code"
        case "codex": return "Codex"
        case "copilot": return "GitHub Copilot"
        case "antigravity-cli": return "Antigravity"
        case "grok": return "Grok Build"
        case "cursor": return "Cursor"
        default: return toolId
        }
    }

    static func usageWebURL(for toolId: String) -> URL? {
        let raw: String?
        switch toolId {
        case "claude":
            raw = "https://claude.ai/new#settings/usage"
        case "codex":
            raw = "https://chatgpt.com/settings/usage?tab=overview"
        case "copilot":
            raw = "https://github.com/settings/copilot/features"
        case "antigravity-cli":
            raw = "https://antigravity.google.com/remote?settingsOpen=true&settingsScreen=Usage"
        case "grok":
            raw = "https://grok.com/dashboard/usage"
        case "cursor":
            raw = "https://cursor.com/dashboard/usage"
        default:
            raw = nil
        }
        return raw.flatMap(URL.init(string:))
    }

    var usageWebURL: URL? {
        Self.usageWebURL(for: tool)
    }

    var displayName: String {
        Self.displayName(for: tool)
    }

    var shortName: String {
        switch tool {
        case "claude": return "Claude"
        case "codex": return "Codex"
        case "copilot": return "Copilot"
        case "antigravity-cli": return "Gemini"
        case "grok": return "Grok"
        case "cursor": return "Cursor"
        default: return tool
        }
    }

    var sharedPlan: String? {
        var plans: [String] = []
        if let plan, !plan.isEmpty {
            plans.append(plan)
        }
        for window in windows {
            if let wPlan = window.plan, !wPlan.isEmpty, !plans.contains(wPlan) {
                plans.append(wPlan)
            }
        }
        return plans.count == 1 ? plans[0] : nil
    }

    var menuBarItem: MenuBarItem? {
        // Group by pool so separate pools (e.g. Copilot chat vs completions, or Antigravity
        // Gemini vs Claude/GPT) are never mistakenly paired together.
        var grouped: [(key: String, windows: [QuotaWindow])] = []
        var indices: [String: Int] = [:]
        for window in windows where !window.unlimited {
            guard window.effectivePercent != nil else { continue }
            let key = window.poolId ?? "__default__"
            if let idx = indices[key] {
                grouped[idx].windows.append(window)
            } else {
                indices[key] = grouped.count
                grouped.append((key: key, windows: [window]))
            }
        }
        guard !grouped.isEmpty else { return nil }

        // Pick the busiest pool (highest peak percent; tie-break by highest short window).
        func poolScore(_ entry: (key: String, windows: [QuotaWindow])) -> (Double, Double) {
            let maxAll = entry.windows.compactMap(\.effectivePercent).max() ?? -1
            let maxShort = entry.windows
                .filter(\.isShortWindow)
                .compactMap(\.effectivePercent)
                .max() ?? -1
            return (maxAll, maxShort)
        }
        guard let best = grouped.max(by: { poolScore($0) < poolScore($1) }) else {
            return nil
        }

        let shortPct = best.windows
            .filter(\.isShortWindow)
            .compactMap(\.effectivePercent)
            .max()
        let overallPct = best.windows
            .filter(\.isOverallWindow)
            .compactMap(\.effectivePercent)
            .max()

        if let shortPct, let overallPct {
            return MenuBarItem(toolId: tool, primaryPercent: shortPct, secondaryPercent: overallPct)
        }
        if let peak = best.windows.compactMap(\.effectivePercent).max() {
            return MenuBarItem(toolId: tool, primaryPercent: peak, secondaryPercent: nil)
        }
        return nil
    }

    var peakPercent: Double? {
        menuBarItem?.primaryPercent
    }

    var hasActiveCard: Bool {
        !windows.isEmpty || !paidUsage.isEmpty
    }

    var statusLabel: String {
        switch status {
        case "available": return "Available"
        case "partial":
            return plan != nil ? "No quota reading available" : "Partial"
        case "not_installed": return "CLI not found"
        case "not_signed_in": return "Sign-in required"
        case "unsupported": return "Usage unavailable in this CLI"
        case "timed_out": return "Timed out"
        default: return "No quota reading available"
        }
    }

    static func sorted(_ readings: [UsageReading], order: [String] = displayOrder) -> [UsageReading] {
        readings.sorted { lhs, rhs in
            let li = order.firstIndex(of: lhs.tool) ?? order.count
            let ri = order.firstIndex(of: rhs.tool) ?? order.count
            if li != ri {
                return li < ri
            }
            let dli = displayOrder.firstIndex(of: lhs.tool) ?? displayOrder.count
            let dri = displayOrder.firstIndex(of: rhs.tool) ?? displayOrder.count
            if dli != dri {
                return dli < dri
            }
            return lhs.tool < rhs.tool
        }
    }
}

struct UsageCachePayload: Codable, Sendable {
    let fetchedAt: String?
    let readings: [UsageReading]
    let toolOrder: [String]?

    enum CodingKeys: String, CodingKey {
        case fetchedAt = "fetched_at"
        case readings
        case toolOrder = "tool_order"
    }

    init(fetchedAt: String?, readings: [UsageReading], toolOrder: [String]? = nil) {
        self.fetchedAt = fetchedAt
        self.readings = readings
        self.toolOrder = toolOrder
    }
}

struct MenuBarItem: Identifiable, Equatable, Sendable {
    let toolId: String
    let primaryPercent: Double
    let secondaryPercent: Double?

    var id: String { toolId }
}
