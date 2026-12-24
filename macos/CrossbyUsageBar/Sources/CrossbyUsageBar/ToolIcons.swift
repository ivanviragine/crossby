import SwiftUI

enum UsagePalette {
    static func brandColor(for toolId: String, dark: Bool) -> Color {
        switch toolId {
        case "claude":
            return dark ? Color(hex: 0xF08C6A) : Color(hex: 0xD96643)
        case "codex":
            return dark ? Color(hex: 0x34D399) : Color(hex: 0x059669)
        case "copilot":
            return dark ? Color(hex: 0xA78BFA) : Color(hex: 0x6D28D9)
        case "antigravity-cli":
            return dark ? Color(hex: 0x60A5FA) : Color(hex: 0x2563EB)
        case "grok":
            return dark ? Color(hex: 0xF3F4F6) : Color(hex: 0x111827)
        case "cursor":
            return dark ? Color(hex: 0x38BDF8) : Color(hex: 0x0284C7)
        default:
            return dark ? Color(hex: 0xE2E8F0) : Color(hex: 0x334155)
        }
    }

    static func primaryInk(dark: Bool) -> Color {
        dark ? Color(hex: 0xF8FAFC) : Color(hex: 0x0F172A)
    }

    static func secondaryInk(dark: Bool) -> Color {
        dark ? Color(hex: 0xCBD5E1) : Color(hex: 0x475569)
    }

    static func statusColor(for percent: Double?, dark: Bool, includeHealthy: Bool = false) -> Color {
        guard let percent else { return primaryInk(dark: dark) }
        if percent > 95 {
            return dark ? Color(hex: 0xF87171) : Color(hex: 0xDC2626)
        }
        if percent > 90 {
            return dark ? Color(hex: 0xFB923C) : Color(hex: 0xEA580C)
        }
        if percent > 80 {
            return dark ? Color(hex: 0xFBBF24) : Color(hex: 0xB45309)
        }
        if includeHealthy && percent < 50 {
            return dark ? Color(hex: 0x34D399) : Color(hex: 0x059669)
        }
        return primaryInk(dark: dark)
    }

    static func barGradient(for percent: Double?, toolId: String, dark: Bool) -> LinearGradient {
        if let percent {
            if percent > 95 {
                return LinearGradient(
                    colors: dark ? [Color(hex: 0xEF4444), Color(hex: 0xFCA5A5)] : [Color(hex: 0xDC2626), Color(hex: 0xF87171)],
                    startPoint: .leading,
                    endPoint: .trailing
                )
            }
            if percent > 90 {
                return LinearGradient(
                    colors: dark ? [Color(hex: 0xF97316), Color(hex: 0xFDBA74)] : [Color(hex: 0xEA580C), Color(hex: 0xFB923C)],
                    startPoint: .leading,
                    endPoint: .trailing
                )
            }
            if percent > 80 {
                return LinearGradient(
                    colors: dark ? [Color(hex: 0xF59E0B), Color(hex: 0xFDE68A)] : [Color(hex: 0xD97706), Color(hex: 0xF59E0B)],
                    startPoint: .leading,
                    endPoint: .trailing
                )
            }
        }
        if toolId == "antigravity-cli" {
            return LinearGradient(
                colors: [Color(hex: 0x3B82F6), Color(hex: 0x6366F1), Color(hex: 0xEC4899)],
                startPoint: .leading,
                endPoint: .trailing
            )
        }
        let base = brandColor(for: toolId, dark: dark)
        return LinearGradient(
            colors: [base, base.opacity(dark ? 0.78 : 0.85)],
            startPoint: .leading,
            endPoint: .trailing
        )
    }

    static func warningPillStyle(for percent: Double, dark: Bool) -> (fill: Color, stroke: Color)? {
        if percent > 95 {
            return dark
                ? (Color(hex: 0x7F1D1D).opacity(0.82), Color(hex: 0xF87171).opacity(0.55))
                : (Color(hex: 0xFEE2E2).opacity(0.95), Color(hex: 0xDC2626).opacity(0.42))
        }
        if percent > 90 {
            return dark
                ? (Color(hex: 0x7C2D12).opacity(0.82), Color(hex: 0xFB923C).opacity(0.55))
                : (Color(hex: 0xFFEDD5).opacity(0.95), Color(hex: 0xEA580C).opacity(0.42))
        }
        if percent > 80 {
            return dark
                ? (Color(hex: 0x78350F).opacity(0.82), Color(hex: 0xFBBF24).opacity(0.55))
                : (Color(hex: 0xFEF3C7).opacity(0.95), Color(hex: 0xD97706).opacity(0.42))
        }
        return nil
    }
}

struct ToolIconView: View {
    let toolId: String
    var size: CGFloat = 14
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        let dark = colorScheme == .dark
        Canvas { context, canvasSize in
            let s = min(canvasSize.width, canvasSize.height) / 16.0
            context.scaleBy(x: s, y: s)

            switch toolId {
            case "claude":
                let color = dark ? Color(hex: 0xF08C6A) : Color(hex: 0xD96643)
                let center = CGPoint(x: 8, y: 8)
                let angles: [Double] = [0, 45, 90, 135]
                for deg in angles {
                    let rad = deg * .pi / 180.0
                    let dx = cos(rad) * 6.2
                    let dy = sin(rad) * 6.2
                    var ray = Path()
                    ray.move(to: CGPoint(x: center.x - dx, y: center.y - dy))
                    ray.addLine(to: CGPoint(x: center.x + dx, y: center.y + dy))
                    context.stroke(
                        ray,
                        with: .color(color),
                        style: StrokeStyle(lineWidth: 1.85, lineCap: .round)
                    )
                }
                context.fill(
                    Path(ellipseIn: CGRect(x: 5.9, y: 5.9, width: 4.2, height: 4.2)),
                    with: .color(color)
                )

            case "codex":
                let bg = dark ? Color(hex: 0x10B981) : Color(hex: 0x059669)
                let ink = dark ? Color(hex: 0x052E16) : Color.white
                let badge = Path(roundedRect: CGRect(x: 1, y: 1, width: 14, height: 14), cornerRadius: 4.2)
                context.fill(badge, with: .color(bg))

                var chevron = Path()
                chevron.move(to: CGPoint(x: 4.6, y: 5.2))
                chevron.addLine(to: CGPoint(x: 7.6, y: 8.0))
                chevron.addLine(to: CGPoint(x: 4.6, y: 10.8))
                context.stroke(
                    chevron,
                    with: .color(ink),
                    style: StrokeStyle(lineWidth: 1.75, lineCap: .round, lineJoin: .round)
                )

                var underscore = Path()
                underscore.move(to: CGPoint(x: 8.7, y: 10.8))
                underscore.addLine(to: CGPoint(x: 11.6, y: 10.8))
                context.stroke(
                    underscore,
                    with: .color(ink),
                    style: StrokeStyle(lineWidth: 1.75, lineCap: .round)
                )

            case "copilot":
                let bg = dark ? Color(hex: 0x8B5CF6) : Color(hex: 0x6D28D9)
                let outer = Path(roundedRect: CGRect(x: 0.8, y: 3.0, width: 14.4, height: 10.0), cornerRadius: 4.8)
                context.fill(outer, with: .color(bg))
                let visor = Path(roundedRect: CGRect(x: 2.5, y: 4.9, width: 11.0, height: 6.2), cornerRadius: 3.1)
                context.fill(visor, with: .color(Color(hex: 0x1E1B4B).opacity(0.36)))
                let leftEye = Path(roundedRect: CGRect(x: 4.5, y: 6.3, width: 2.3, height: 3.5), cornerRadius: 1.15)
                let rightEye = Path(roundedRect: CGRect(x: 9.2, y: 6.3, width: 2.3, height: 3.5), cornerRadius: 1.15)
                context.fill(leftEye, with: .color(.white))
                context.fill(rightEye, with: .color(.white))

            case "antigravity-cli":
                var star = Path()
                star.move(to: CGPoint(x: 8, y: 0.8))
                star.addCurve(to: CGPoint(x: 15.2, y: 8), control1: CGPoint(x: 8.7, y: 5.2), control2: CGPoint(x: 10.8, y: 7.3))
                star.addCurve(to: CGPoint(x: 8, y: 15.2), control1: CGPoint(x: 10.8, y: 8.7), control2: CGPoint(x: 8.7, y: 10.8))
                star.addCurve(to: CGPoint(x: 0.8, y: 8), control1: CGPoint(x: 7.3, y: 10.8), control2: CGPoint(x: 5.2, y: 8.7))
                star.addCurve(to: CGPoint(x: 8, y: 0.8), control1: CGPoint(x: 5.2, y: 7.3), control2: CGPoint(x: 7.3, y: 5.2))
                star.closeSubpath()
                let gradient = Gradient(colors: [
                    Color(hex: 0x3B82F6),
                    Color(hex: 0x6366F1),
                    Color(hex: 0xEC4899),
                ])
                context.fill(
                    star,
                    with: .linearGradient(
                        gradient,
                        startPoint: CGPoint(x: 1, y: 1),
                        endPoint: CGPoint(x: 15, y: 15)
                    )
                )

            case "grok":
                let bg = dark ? Color(hex: 0xF8FAFC) : Color(hex: 0x111827)
                let fg = dark ? Color(hex: 0x0F172A) : Color.white
                context.fill(Path(ellipseIn: CGRect(x: 1.2, y: 1.2, width: 13.6, height: 13.6)), with: .color(bg))
                context.stroke(
                    Path(ellipseIn: CGRect(x: 4.4, y: 4.4, width: 7.2, height: 7.2)),
                    with: .color(fg),
                    lineWidth: 1.6
                )
                var slash = Path()
                slash.move(to: CGPoint(x: 4.0, y: 12.2))
                slash.addLine(to: CGPoint(x: 12.2, y: 3.8))
                context.stroke(
                    slash,
                    with: .color(fg),
                    style: StrokeStyle(lineWidth: 1.85, lineCap: .round)
                )

            default: // cursor cube
                let topColor = dark ? Color(hex: 0x38BDF8) : Color(hex: 0x0284C7)
                let leftColor = dark ? Color(hex: 0x94A3B8) : Color(hex: 0x1E293B)
                let rightColor = dark ? Color(hex: 0xE2E8F0) : Color(hex: 0x475569)

                var top = Path()
                top.addLines([CGPoint(x: 8, y: 1.2), CGPoint(x: 14.2, y: 4.7), CGPoint(x: 8, y: 8.2), CGPoint(x: 1.8, y: 4.7)])
                top.closeSubpath()
                context.fill(top, with: .color(topColor))

                var left = Path()
                left.addLines([CGPoint(x: 1.8, y: 4.7), CGPoint(x: 8, y: 8.2), CGPoint(x: 8, y: 14.8), CGPoint(x: 1.8, y: 11.3)])
                left.closeSubpath()
                context.fill(left, with: .color(leftColor))

                var right = Path()
                right.addLines([CGPoint(x: 14.2, y: 4.7), CGPoint(x: 8, y: 8.2), CGPoint(x: 8, y: 14.8), CGPoint(x: 14.2, y: 11.3)])
                right.closeSubpath()
                context.fill(right, with: .color(rightColor))
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}

extension Color {
    init(hex: UInt32, opacity: Double = 1.0) {
        let r = Double((hex >> 16) & 0xFF) / 255.0
        let g = Double((hex >> 8) & 0xFF) / 255.0
        let b = Double(hex & 0xFF) / 255.0
        self.init(.sRGB, red: r, green: g, blue: b, opacity: opacity)
    }
}
