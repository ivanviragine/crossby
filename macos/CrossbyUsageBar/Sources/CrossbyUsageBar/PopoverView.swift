import SwiftUI

struct PopoverView: View {
    @ObservedObject var store: UsageStore
    var onQuit: () -> Void
    var previewDate: Date? = nil
    var useOpaquePreviewBackground: Bool = false

    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        let dark = colorScheme == .dark
        Group {
            if store.showingDevices && !useOpaquePreviewBackground {
                DevicesView(store: store, onBack: {
                    store.showingDevices = false
                })
            } else if store.showingToolOrder && !useOpaquePreviewBackground {
                ReorderToolsView(store: store, onBack: {
                    store.showingToolOrder = false
                })
            } else if let previewDate {
                content(now: previewDate, dark: dark)
            } else {
                TimelineView(.periodic(from: .now, by: 30)) { context in
                    content(now: context.date, dark: dark)
                }
            }
        }
        .frame(width: 372)
        .background {
            if useOpaquePreviewBackground {
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .fill(dark ? Color(hex: 0x161922) : Color(hex: 0xF1F5F9))
            } else {
                Rectangle().fill(.ultraThinMaterial)
            }
        }
    }

    @ViewBuilder
    private func content(now: Date, dark: Bool) -> some View {
        VStack(spacing: 0) {
            header(now: now, dark: dark)
                .padding(.horizontal, 14)
                .padding(.top, 11)
                .padding(.bottom, 8)

            Divider()
                .opacity(dark ? 0.35 : 0.6)

            if store.activeReadings.isEmpty && store.inactiveReadings.isEmpty {
                emptyState(dark: dark)
            } else {
                let cards = VStack(spacing: 7) {
                    if let error = store.lastError {
                        errorBanner(message: error, hasCached: store.isUsingCache && !store.activeReadings.isEmpty, dark: dark)
                    }

                    ForEach(store.activeReadings) { reading in
                        ToolCardView(reading: reading, now: now, dark: dark)
                    }

                    if !store.inactiveReadings.isEmpty {
                        inactiveCard(readings: store.inactiveReadings, dark: dark)
                    }
                }
                .padding(.horizontal, 11)
                .padding(.vertical, 9)

                if useOpaquePreviewBackground {
                    cards
                } else {
                    ScrollView(.vertical, showsIndicators: false) {
                        cards
                    }
                    .frame(maxHeight: 620)
                }
            }

            Divider()
                .opacity(dark ? 0.35 : 0.6)

            footer(dark: dark)
                .padding(.horizontal, 11)
                .padding(.vertical, 8)
        }
    }

    private func header(now: Date, dark: Bool) -> some View {
        HStack(spacing: 10) {
            CrossbyLogoView(size: 30)

            VStack(alignment: .leading, spacing: 1) {
                Text("Crossby Usage")
                    .font(.system(size: 13.5, weight: .bold, design: .rounded))
                    .foregroundStyle(UsagePalette.primaryInk(dark: dark))

                Text(subtitleText(now: now))
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(
                        store.isUsingCache && store.lastError != nil
                            ? UsagePalette.statusColor(for: 85, dark: dark)
                            : UsagePalette.secondaryInk(dark: dark)
                    )
            }

            Spacer()

            Button(action: { store.refresh() }) {
                Group {
                    if store.isRefreshing {
                        ProgressView()
                            .controlSize(.small)
                            .scaleEffect(0.75)
                    } else {
                        Image(systemName: "arrow.clockwise")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                    }
                }
                .frame(width: 26, height: 26)
                .background(
                    Circle()
                        .fill(dark ? Color.white.opacity(0.10) : Color.black.opacity(0.06))
                )
            }
            .buttonStyle(.plain)
            .help("Refresh usage now")
            .disabled(store.isRefreshing)
        }
    }

    private func subtitleText(now: Date) -> String {
        if store.isRefreshing && store.lastUpdated == nil {
            return "Fetching quotas…"
        }
        guard let lastUpdated = store.lastUpdated else {
            return store.lastError ?? "Waiting for first reading…"
        }
        let age = DateParsing.relativeAge(of: lastUpdated, from: now)
        if store.isRefreshing {
            return "Refreshing · last \(age)"
        }
        if store.isUsingCache && store.lastError != nil {
            return "Cached · \(age)"
        }
        return "Updated \(age)"
    }

    private func errorBanner(message: String, hasCached: Bool, dark: Bool) -> some View {
        HStack(spacing: 7) {
            Image(systemName: "exclamationmark.triangle.fill")
                .font(.system(size: 11.5, weight: .semibold))
                .foregroundStyle(UsagePalette.statusColor(for: 92, dark: dark))
            Text(hasCached ? "Refresh failed: \(message)" : message)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                .lineLimit(2)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .background(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .fill(dark ? Color(hex: 0x7C2D12).opacity(0.45) : Color(hex: 0xFFEDD5))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .strokeBorder(dark ? Color(hex: 0xFB923C).opacity(0.4) : Color(hex: 0xEA580C).opacity(0.3), lineWidth: 0.75)
        )
    }

    private func emptyState(dark: Bool) -> some View {
        VStack(spacing: 8) {
            Image(systemName: store.isRefreshing ? "hourglass" : "gauge.with.dots.needle.0percent")
                .font(.system(size: 24, weight: .medium))
                .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
            Text(store.isRefreshing ? "Reading account quotas…" : (store.lastError ?? "No quota readings yet"))
                .font(.system(size: 12.5, weight: .semibold))
                .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 34)
        .padding(.horizontal, 20)
    }

    private func inactiveCard(readings: [UsageReading], dark: Bool) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("OTHER TOOLS")
                .font(.system(size: 9.5, weight: .bold))
                .tracking(0.6)
                .foregroundStyle(UsagePalette.secondaryInk(dark: dark))

            ForEach(readings) { reading in
                HStack(spacing: 8) {
                    ToolIconView(toolId: reading.tool, size: 13)
                    Text(reading.displayName)
                        .font(.system(size: 11.5, weight: .semibold))
                        .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                    if let plan = reading.plan, !plan.isEmpty {
                        PlanBadge(text: plan, toolId: reading.tool, dark: dark)
                    }
                    Spacer()
                    Text(reading.statusLabel)
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
                        .lineLimit(1)
                    if let webURL = reading.usageWebURL {
                        ExternalLinkButton(url: webURL, toolName: reading.displayName, dark: dark)
                    }
                }
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 9)
        .background(cardBackground(dark: dark))
        .overlay(cardBorder(dark: dark))
    }

    private func footer(dark: Bool) -> some View {
        let intervals: [TimeInterval] = [60, 120, 300, 600, 900]
        return HStack(spacing: 6) {
            FooterButton(
                title: store.didCopyJSON ? "Copied" : "Copy JSON",
                systemImage: store.didCopyJSON ? "checkmark" : "doc.on.doc",
                tint: store.didCopyJSON ? UsagePalette.statusColor(for: 10, dark: dark, includeHealthy: true) : nil,
                dark: dark
            ) {
                store.copyJSON()
            }

            FooterIconButton(systemImage: "folder", help: "Reveal usage cache", dark: dark) {
                store.revealCacheFile()
            }

            FooterIconButton(systemImage: "arrow.up.arrow.down", help: "Reorder tools", dark: dark) {
                store.showingToolOrder = true
            }

            Button {
                store.showingDevices = true
            } label: {
                ZStack(alignment: .topTrailing) {
                    Image(systemName: "iphone")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                        .frame(width: 24, height: 24)
                        .background(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .fill(dark ? Color.white.opacity(0.08) : Color.black.opacity(0.05))
                        )
                    if store.isRelayConfigured {
                        Circle()
                            .fill(
                                store.lastSyncError != nil
                                    ? UsagePalette.statusColor(for: 92, dark: dark)
                                    : UsagePalette.statusColor(for: 10, dark: dark, includeHealthy: true)
                            )
                            .frame(width: 6, height: 6)
                            .offset(x: 1, y: -1)
                    }
                }
            }
            .buttonStyle(.plain)
            .help("Mobile devices & relay sync")

            Spacer()

            Button {
                let currentIdx = intervals.firstIndex(of: store.refreshInterval) ?? 2
                let next = intervals[(currentIdx + 1) % intervals.count]
                store.setRefreshInterval(next)
            } label: {
                HStack(spacing: 3.5) {
                    Image(systemName: "clock")
                        .font(.system(size: 10.5, weight: .semibold))
                    Text("\(Int(store.refreshInterval / 60))m")
                        .font(.system(size: 11, weight: .semibold))
                        .monospacedDigit()
                }
                .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                .padding(.horizontal, 8)
                .padding(.vertical, 4.5)
                .background(
                    RoundedRectangle(cornerRadius: 7, style: .continuous)
                        .fill(dark ? Color.white.opacity(0.08) : Color.black.opacity(0.05))
                )
            }
            .buttonStyle(.plain)
            .help("Click to cycle refresh interval (1m, 2m, 5m, 10m, 15m)")

            Button {
                store.setLaunchAtLogin(!store.launchAtLogin)
            } label: {
                Image(systemName: store.launchAtLogin ? "bolt.fill" : "bolt")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(
                        store.launchAtLogin
                            ? UsagePalette.statusColor(for: 10, dark: dark, includeHealthy: true)
                            : UsagePalette.primaryInk(dark: dark)
                    )
                    .frame(width: 24, height: 24)
                    .background(
                        RoundedRectangle(cornerRadius: 7, style: .continuous)
                            .fill(
                                store.launchAtLogin
                                    ? UsagePalette.statusColor(for: 10, dark: dark, includeHealthy: true).opacity(dark ? 0.18 : 0.12)
                                    : (dark ? Color.white.opacity(0.08) : Color.black.opacity(0.05))
                            )
                    )
            }
            .buttonStyle(.plain)
            .help(store.launchAtLogin ? "Launch at Login: On" : "Launch at Login: Off")

            FooterIconButton(systemImage: "power", help: "Quit Crossby Usage", dark: dark) {
                onQuit()
            }
        }
    }

    private func cardBackground(dark: Bool) -> some View {
        RoundedRectangle(cornerRadius: 12, style: .continuous)
            .fill(dark ? Color(hex: 0x1E222E).opacity(0.92) : Color.white.opacity(0.94))
    }

    private func cardBorder(dark: Bool) -> some View {
        RoundedRectangle(cornerRadius: 12, style: .continuous)
            .strokeBorder(dark ? Color.white.opacity(0.11) : Color.black.opacity(0.08), lineWidth: 0.75)
    }
}

private struct ToolCardView: View {
    let reading: UsageReading
    let now: Date
    let dark: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 7) {
                ToolIconView(toolId: reading.tool, size: 17)
                Text(reading.displayName)
                    .font(.system(size: 13, weight: .bold, design: .rounded))
                    .foregroundStyle(UsagePalette.primaryInk(dark: dark))

                if let plan = reading.sharedPlan {
                    PlanBadge(text: plan, toolId: reading.tool, dark: dark)
                }

                Spacer()

                if reading.status == "partial" && !reading.windows.isEmpty {
                    Text("partial")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(UsagePalette.statusColor(for: 85, dark: dark))
                }

                if let webURL = reading.usageWebURL {
                    ExternalLinkButton(url: webURL, toolName: reading.displayName, dark: dark)
                }
            }

            if !reading.windows.isEmpty {
                VStack(spacing: 7) {
                    ForEach(reading.windows) { window in
                        WindowRowView(
                            window: window,
                            toolId: reading.tool,
                            sharedPlan: reading.sharedPlan,
                            now: now,
                            dark: dark
                        )
                    }
                }
            } else {
                Text(reading.statusLabel)
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
            }

            if !reading.paidUsage.isEmpty {
                ForEach(reading.paidUsage) { spend in
                    HStack(spacing: 5) {
                        Image(systemName: "creditcard")
                            .font(.system(size: 10, weight: .semibold))
                        Text(spend.source)
                            .font(.system(size: 10.5, weight: .medium))
                        Spacer()
                        let modeSuffix = spend.mode.map { " · \($0)" } ?? ""
                        Text("\(spend.formattedAmount)\(modeSuffix)")
                            .font(.system(size: 10.5, weight: .semibold))
                            .monospacedDigit()
                    }
                    .foregroundStyle(
                        spend.usedCents > 0
                            ? UsagePalette.statusColor(for: 85, dark: dark)
                            : UsagePalette.secondaryInk(dark: dark)
                    )
                    .padding(.top, 1)
                }
            }
        }
        .padding(.horizontal, 11)
        .padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(dark ? Color(hex: 0x1E222E).opacity(0.92) : Color.white.opacity(0.94))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(dark ? Color.white.opacity(0.11) : Color.black.opacity(0.08), lineWidth: 0.75)
        )
    }
}

private struct WindowRowView: View {
    let window: QuotaWindow
    let toolId: String
    let sharedPlan: String?
    let now: Date
    let dark: Bool

    var body: some View {
        let percent = window.effectivePercent
        let clamped = max(0, min(1, (percent ?? 0) / 100.0))
        let resetStr = window.resetText(from: now)

        VStack(alignment: .leading, spacing: 3.5) {
            HStack(alignment: .firstTextBaseline, spacing: 5) {
                Text(window.displayLabel(forTool: toolId, sharedPlan: sharedPlan))
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(UsagePalette.primaryInk(dark: dark))

                if let period = window.periodBadge {
                    Text(period)
                        .font(.system(size: 9.5, weight: .bold, design: .rounded))
                        .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
                        .padding(.horizontal, 5)
                        .padding(.vertical, 1)
                        .background(
                            Capsule(style: .continuous)
                                .fill(dark ? Color.white.opacity(0.09) : Color.black.opacity(0.06))
                        )
                }

                Spacer()

                if window.unlimited {
                    Text("Unlimited")
                        .font(.system(size: 11.5, weight: .bold, design: .rounded))
                        .foregroundStyle(UsagePalette.statusColor(for: 10, dark: dark, includeHealthy: true))
                } else if let percent {
                    Text(formatPercent(percent))
                        .font(.system(size: 12, weight: .bold, design: .rounded))
                        .monospacedDigit()
                        .foregroundStyle(UsagePalette.statusColor(for: percent, dark: dark, includeHealthy: true))
                } else {
                    Text("—")
                        .font(.system(size: 12, weight: .bold, design: .rounded))
                        .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
                }
            }

            if !window.unlimited {
                GeometryReader { proxy in
                    let fillWidth = percent == nil ? 0 : max(percent! > 0 ? 4 : 0, proxy.size.width * clamped)
                    ZStack(alignment: .leading) {
                        Capsule(style: .continuous)
                            .fill(dark ? Color.white.opacity(0.11) : Color.black.opacity(0.08))
                        if fillWidth > 0 {
                            Capsule(style: .continuous)
                                .fill(UsagePalette.barGradient(for: percent, toolId: toolId, dark: dark))
                                .frame(width: fillWidth)
                        }
                    }
                }
                .frame(height: 6)
            }

            if window.detailText != nil || resetStr != nil {
                HStack(spacing: 4) {
                    if let detail = window.detailText {
                        Text(detail)
                            .font(.system(size: 10.5, weight: .medium))
                            .monospacedDigit()
                            .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
                    }
                    Spacer()
                    if let resetStr {
                        let resetTint = UsagePalette.resetColor(to: window.resetDate, from: now, dark: dark)
                        HStack(spacing: 3) {
                            Image(systemName: "arrow.counterclockwise")
                                .font(.system(size: 8.5, weight: .bold))
                            Text(resetStr)
                                .font(.system(size: 10.5, weight: .semibold))
                                .monospacedDigit()
                        }
                        .foregroundStyle(resetTint)
                    }
                }
            }
        }
    }

    private func formatPercent(_ value: Double) -> String {
        if value >= 99.95 || value == value.rounded() {
            return String(format: "%.0f%%", value)
        }
        if value < 10 {
            return String(format: "%.1f%%", value)
        }
        return String(format: "%.0f%%", value)
    }
}

private struct PlanBadge: View {
    let text: String
    let toolId: String
    let dark: Bool

    var body: some View {
        let tint = UsagePalette.brandColor(for: toolId, dark: dark)
        Text(text)
            .font(.system(size: 10, weight: .semibold, design: .rounded))
            .foregroundStyle(tint)
            .padding(.horizontal, 6)
            .padding(.vertical, 1.5)
            .background(
                Capsule(style: .continuous)
                    .fill(tint.opacity(dark ? 0.18 : 0.12))
            )
            .overlay(
                Capsule(style: .continuous)
                    .strokeBorder(tint.opacity(dark ? 0.35 : 0.25), lineWidth: 0.6)
            )
    }
}

private struct ExternalLinkButton: View {
    let url: URL
    let toolName: String
    let dark: Bool

    var body: some View {
        Button {
            NSWorkspace.shared.open(url)
        } label: {
            Image(systemName: "arrow.up.right.square")
                .font(.system(size: 11.5, weight: .semibold))
                .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
                .frame(width: 20, height: 20)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help("Open \(toolName) usage page")
        .accessibilityLabel("Open \(toolName) usage page")
    }
}

private struct FooterButton: View {
    let title: String
    let systemImage: String
    var tint: Color? = nil
    let dark: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 4.5) {
                Image(systemName: systemImage)
                    .font(.system(size: 10.5, weight: .semibold))
                Text(title)
                    .font(.system(size: 11, weight: .semibold))
            }
            .foregroundStyle(tint ?? UsagePalette.primaryInk(dark: dark))
            .padding(.horizontal, 9)
            .padding(.vertical, 4.5)
            .background(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .fill(dark ? Color.white.opacity(0.08) : Color.black.opacity(0.05))
            )
        }
        .buttonStyle(.plain)
    }
}

private struct FooterIconButton: View {
    let systemImage: String
    let help: String
    let dark: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: systemImage)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                .frame(width: 24, height: 24)
                .background(
                    RoundedRectangle(cornerRadius: 7, style: .continuous)
                        .fill(dark ? Color.white.opacity(0.08) : Color.black.opacity(0.05))
                )
        }
        .buttonStyle(.plain)
        .help(help)
    }
}
