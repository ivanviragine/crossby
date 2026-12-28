import SwiftUI

struct MenuBarStripView: View {
    let items: [MenuBarItem]
    let hasError: Bool
    let isRefreshing: Bool
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        let dark = colorScheme == .dark
        HStack(spacing: 5) {
            CrossbyLogoView(size: 15)

            if items.isEmpty {
                HStack(spacing: 3.5) {
                    if hasError {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .font(.system(size: 10.5, weight: .semibold))
                            .foregroundStyle(UsagePalette.statusColor(for: 92, dark: dark))
                    }
                    Text(hasError ? "!" : (isRefreshing ? "…" : "—"))
                        .font(.system(size: 11, weight: .bold, design: .rounded))
                        .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                }
            } else {
                RoundedRectangle(cornerRadius: 0.5)
                    .fill(dark ? Color.white.opacity(0.26) : Color.black.opacity(0.18))
                    .frame(width: 1, height: 12)
                    .padding(.horizontal, 1)

                ForEach(items) { item in
                    HStack(spacing: 3) {
                        ToolIconView(toolId: item.toolId, size: 12)
                        HStack(spacing: 0) {
                            if let secondary = item.secondaryPercent {
                                Text(String(format: "%.0f", item.primaryPercent))
                                    .foregroundStyle(UsagePalette.statusColor(for: item.primaryPercent, dark: dark))
                                Text("/")
                                    .foregroundStyle(UsagePalette.secondaryInk(dark: dark).opacity(0.7))
                                Text(String(format: "%.0f%%", secondary))
                                    .foregroundStyle(UsagePalette.statusColor(for: secondary, dark: dark))
                            } else {
                                Text(String(format: "%.0f%%", item.primaryPercent))
                                    .foregroundStyle(UsagePalette.statusColor(for: item.primaryPercent, dark: dark))
                            }
                        }
                        .font(.system(size: 11, weight: .bold, design: .rounded))
                        .monospacedDigit()
                    }
                    .padding(.horizontal, 1.5)
                }
            }
        }
        .padding(.horizontal, 3)
        .frame(height: 22)
        .fixedSize(horizontal: true, vertical: true)
    }
}
