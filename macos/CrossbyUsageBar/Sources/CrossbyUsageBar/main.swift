import AppKit
import SwiftUI

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private var store: UsageStore?
    private var controller: StatusBarController?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        let store = UsageStore(autoStart: true)
        let controller = StatusBarController(store: store)
        self.store = store
        self.controller = controller
    }
}

@MainActor
private func renderPreviews(to outputDir: URL) -> Int32 {
    do {
        try FileManager.default.createDirectory(at: outputDir, withIntermediateDirectories: true)
    } catch {
        fputs("Failed to create output dir: \(error)\n", stderr)
        return 1
    }

    let store = UsageStore(autoStart: false, loadRelay: false)
    let previewNow = store.lastUpdated ?? Date()

    for (name, scheme) in [("light", ColorScheme.light), ("dark", ColorScheme.dark)] {
        let stripView = MenuBarStripView(
            items: store.menuBarItems,
            hasError: false,
            isRefreshing: false
        )
        .padding(.vertical, 3)
        .padding(.horizontal, 6)
        .background(scheme == .dark ? Color(hex: 0x1E2028) : Color(hex: 0xF3F4F6))
        .environment(\.colorScheme, scheme)

        let stripRenderer = ImageRenderer(content: stripView)
        stripRenderer.scale = 3.0
        if let cgImage = stripRenderer.cgImage {
            let rep = NSBitmapImageRep(cgImage: cgImage)
            if let png = rep.representation(using: .png, properties: [:]) {
                try? png.write(to: outputDir.appendingPathComponent("native-strip-\(name).png"))
            }
        }

        let popoverView = PopoverView(
            store: store,
            onQuit: {},
            previewDate: previewNow,
            useOpaquePreviewBackground: true
        )
        .environment(\.colorScheme, scheme)

        let popoverRenderer = ImageRenderer(content: popoverView)
        popoverRenderer.scale = 2.0
        if let cgImage = popoverRenderer.cgImage {
            let rep = NSBitmapImageRep(cgImage: cgImage)
            if let png = rep.representation(using: .png, properties: [:]) {
                try? png.write(to: outputDir.appendingPathComponent("native-popover-\(name).png"))
            }
        }
    }

    print("Rendered native previews to \(outputDir.path)")
    return 0
}

let args = CommandLine.arguments
if args.count >= 2 && args[1] == "--render-preview" {
    let target = args.count >= 3 ? URL(fileURLWithPath: args[2]) : URL(fileURLWithPath: "/tmp")
    MainActor.assumeIsolated {
        let code = renderPreviews(to: target)
        exit(code)
    }
} else {
    MainActor.assumeIsolated {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.run()
    }
}
