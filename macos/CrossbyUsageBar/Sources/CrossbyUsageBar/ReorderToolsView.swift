import SwiftUI

struct ReorderToolsView: View {
    @ObservedObject var store: UsageStore
    var onBack: () -> Void
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        let dark = colorScheme == .dark
        let tools = store.orderedToolIDs
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Button(action: onBack) {
                    Image(systemName: "chevron.left")
                        .font(.system(size: 12, weight: .bold))
                        .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                        .frame(width: 24, height: 24)
                        .background(
                            Circle().fill(dark ? Color.white.opacity(0.10) : Color.black.opacity(0.06))
                        )
                }
                .buttonStyle(.plain)

                Text("Tool Order")
                    .font(.system(size: 13.5, weight: .bold, design: .rounded))
                    .foregroundStyle(UsagePalette.primaryInk(dark: dark))

                Spacer()

                Button("Reset") {
                    store.resetToolOrder()
                }
                .font(.system(size: 11.5, weight: .semibold))
                .foregroundStyle(
                    store.hasCustomToolOrder
                        ? UsagePalette.brandColor(for: "antigravity-cli", dark: dark)
                        : UsagePalette.secondaryInk(dark: dark)
                )
                .buttonStyle(.plain)
                .disabled(!store.hasCustomToolOrder)
            }
            .padding(.horizontal, 14)
            .padding(.top, 11)
            .padding(.bottom, 8)

            Divider().opacity(dark ? 0.35 : 0.6)

            VStack(alignment: .leading, spacing: 9) {
                Text("Updates the menu bar strip, popover cards, and synced phones.")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(UsagePalette.secondaryInk(dark: dark))

                VStack(spacing: 6) {
                    ForEach(Array(tools.enumerated()), id: \.element) { index, toolId in
                        HStack(spacing: 9) {
                            ToolIconView(toolId: toolId, size: 15)
                            Text(UsageReading.displayName(for: toolId))
                                .font(.system(size: 12.5, weight: .semibold))
                                .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                            Spacer()
                            HStack(spacing: 4) {
                                MoveArrowButton(
                                    systemImage: "chevron.up",
                                    disabled: index == 0,
                                    dark: dark,
                                    help: "Move up"
                                ) {
                                    store.moveTool(id: toolId, delta: -1)
                                }
                                MoveArrowButton(
                                    systemImage: "chevron.down",
                                    disabled: index == tools.count - 1,
                                    dark: dark,
                                    help: "Move down"
                                ) {
                                    store.moveTool(id: toolId, delta: 1)
                                }
                            }
                        }
                        .padding(.horizontal, 10)
                        .padding(.vertical, 7)
                        .background(
                            RoundedRectangle(cornerRadius: 10, style: .continuous)
                                .fill(dark ? Color(hex: 0x1E222E).opacity(0.92) : Color.white.opacity(0.94))
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 10, style: .continuous)
                                .strokeBorder(dark ? Color.white.opacity(0.11) : Color.black.opacity(0.08), lineWidth: 0.75)
                        )
                    }
                }
            }
            .padding(.horizontal, 11)
            .padding(.vertical, 10)
        }
    }
}

private struct MoveArrowButton: View {
    let systemImage: String
    let disabled: Bool
    let dark: Bool
    let help: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: systemImage)
                .font(.system(size: 10, weight: .bold))
                .foregroundStyle(
                    disabled
                        ? UsagePalette.secondaryInk(dark: dark).opacity(0.35)
                        : UsagePalette.primaryInk(dark: dark)
                )
                .frame(width: 24, height: 22)
                .background(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .fill(dark ? Color.white.opacity(disabled ? 0.03 : 0.09) : Color.black.opacity(disabled ? 0.02 : 0.06))
                )
        }
        .buttonStyle(.plain)
        .disabled(disabled)
        .help(help)
    }
}
