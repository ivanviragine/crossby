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

    static func resetColor(to target: Date?, from now: Date, dark: Bool) -> Color {
        guard let target else { return secondaryInk(dark: dark) }
        let seconds = target.timeIntervalSince(now)
        if seconds <= 3600 {
            // Resetting or under 1 hour away.
            return dark ? Color(hex: 0x34D399) : Color(hex: 0x059669)
        }
        if seconds <= 6 * 3600 {
            // Coming up later today (1–6h).
            return dark ? Color(hex: 0x38BDF8) : Color(hex: 0x0284C7)
        }
        if seconds <= 48 * 3600 {
            // Within 2 days (6–48h).
            return dark ? Color(hex: 0x818CF8) : Color(hex: 0x4F46E5)
        }
        if seconds <= 5 * 24 * 3600 {
            // A few days out (2–5d).
            return dark ? Color(hex: 0xFBBF24) : Color(hex: 0xB45309)
        }
        // Long wait (>5d).
        return dark ? Color(hex: 0xFB923C) : Color(hex: 0xC2410C)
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
                // OpenAI / Codex interwoven 6-loop hexagonal blossom.
                let strokeColor = dark ? Color(hex: 0x34D399) : Color(hex: 0x059669)
                let center = CGPoint(x: 8, y: 8)
                for i in 0..<6 {
                    context.drawLayer { layer in
                        layer.translateBy(x: center.x, y: center.y)
                        layer.rotate(by: .degrees(Double(i) * 60.0))
                        let petal = Path(
                            roundedRect: CGRect(x: -1.1, y: -6.3, width: 4.5, height: 8.6),
                            cornerRadius: 2.25
                        )
                        layer.stroke(petal, with: .color(strokeColor), lineWidth: 1.25)
                    }
                }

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

struct CrossbyLogoView: View {
    var size: CGFloat = 16
    @Environment(\.colorScheme) private var colorScheme

    private static let cachedImage: NSImage? = {
        if let bundled = Bundle.main.url(forResource: "crossby-icon", withExtension: "png"),
           let image = NSImage(contentsOf: bundled) {
            return image
        }
        if let execDir = Bundle.main.executableURL?.deletingLastPathComponent() {
            let candidates = [
                execDir.appendingPathComponent("../Resources/crossby-icon.png").standardized,
                execDir.appendingPathComponent("../../../Resources/crossby-icon.png").standardized,
            ]
            for url in candidates {
                if let image = NSImage(contentsOf: url) {
                    return image
                }
            }
        }
        return nil
    }()

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: size * 0.24, style: .continuous)
        Group {
            if let image = Self.cachedImage {
                Image(nsImage: image)
                    .resizable()
                    .interpolation(.high)
                    .scaledToFill()
            } else {
                ZStack {
                    Color(hex: 0x182E46)
                    Image(systemName: "gauge.with.dots.needle.67percent")
                        .font(.system(size: size * 0.55, weight: .bold))
                        .foregroundStyle(.white)
                }
            }
        }
        .frame(width: size, height: size)
        .clipShape(shape)
        .overlay(
            shape.strokeBorder(
                colorScheme == .dark ? Color.white.opacity(0.22) : Color.black.opacity(0.14),
                lineWidth: 0.6
            )
        )
        .accessibilityHidden(true)
    }
}
