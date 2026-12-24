import SwiftUI

struct MenuBarStripView: View {
    let items: [MenuBarItem]
    let hasError: Bool
    let isRefreshing: Bool
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        let dark = colorScheme == .dark
        HStack(spacing: 6) {
            if items.isEmpty {
                HStack(spacing: 4) {
                    Image(systemName: hasError ? "exclamationmark.triangle.fill" : "gauge.with.dots.needle.33percent")
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(hasError ? UsagePalette.statusColor(for: 92, dark: dark) : UsagePalette.primaryInk(dark: dark))
                    Text(hasError ? "AI !" : (isRefreshing ? "…" : "AI —"))
                        .font(.system(size: 11.5, weight: .bold, design: .rounded))
                        .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                }
            } else {
                ForEach(items) { item in
                    let pill = UsagePalette.warningPillStyle(for: item.percent, dark: dark)
                    HStack(spacing: 3.5) {
                        ToolIconView(toolId: item.toolId, size: 12.5)
                        Text(String(format: "%.0f%%", item.percent))
                            .font(.system(size: 11.5, weight: .bold, design: .rounded))
                            .monospacedDigit()
                            .foregroundStyle(UsagePalette.statusColor(for: item.percent, dark: dark))
                    }
                    .padding(.horizontal, pill == nil ? 1.5 : 5.5)
                    .padding(.vertical, pill == nil ? 0 : 2)
                    .background {
                        if let pill {
                            Capsule(style: .continuous)
                                .fill(pill.fill)
                        }
                    }
                    .overlay {
                        if let pill {
                            Capsule(style: .continuous)
                                .strokeBorder(pill.stroke, lineWidth: 0.75)
                        }
                    }
                }
            }
        }
        .padding(.horizontal, 4)
        .frame(height: 22)
        .fixedSize(horizontal: true, vertical: true)
    }
}
