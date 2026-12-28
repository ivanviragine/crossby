import AppKit
import Combine
import SwiftUI

@MainActor
final class StatusBarController: NSObject, NSPopoverDelegate {
    private let store: UsageStore
    private let statusItem: NSStatusItem
    private let popover: NSPopover
    private var cancellables = Set<AnyCancellable>()
    private var appearanceObservation: NSKeyValueObservation?
    private var eventMonitor: Any?

    init(store: UsageStore) {
        self.store = store
        self.statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        self.popover = NSPopover()
        super.init()

        configureStatusButton()
        configurePopover()
        observeStore()
        updateStrip()
    }

    private func configureStatusButton() {
        guard let button = statusItem.button else { return }
        button.title = ""
        button.imagePosition = .imageOnly
        button.imageScaling = .scaleNone
        button.target = self
        button.action = #selector(handleStatusClick(_:))
        button.sendAction(on: [.leftMouseUp, .rightMouseUp])
        button.setAccessibilityLabel("Crossby Usage")

        // Track the menu bar's actual appearance (handles dark wallpapers in Light mode).
        appearanceObservation = button.observe(\.effectiveAppearance, options: [.new]) { [weak self] _, _ in
            Task { @MainActor [weak self] in
                self?.updateStrip()
            }
        }
    }

    private func configurePopover() {
        popover.behavior = .transient
        popover.animates = true
        popover.delegate = self
        let contentView = PopoverView(store: store, onQuit: {
            NSApp.terminate(nil)
        })
        let controller = NSHostingController(rootView: contentView)
        popover.contentViewController = controller
    }

    private func observeStore() {
        store.$readings
            .combineLatest(store.$isRefreshing, store.$lastError)
            .receive(on: RunLoop.main)
            .sink { [weak self] _, _, _ in
                self?.updateStrip()
            }
            .store(in: &cancellables)
    }

    private func isButtonDark(_ button: NSStatusBarButton) -> Bool {
        button.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
    }

    private func updateStrip() {
        guard let button = statusItem.button else { return }
        let scheme: ColorScheme = isButtonDark(button) ? .dark : .light
        let strip = MenuBarStripView(
            items: store.menuBarItems,
            hasError: store.lastError != nil && store.menuBarItems.isEmpty,
            isRefreshing: store.isRefreshing
        )
        .environment(\.colorScheme, scheme)

        let scale = button.window?.backingScaleFactor ?? NSScreen.main?.backingScaleFactor ?? 2.0
        let renderer = ImageRenderer(content: strip)
        renderer.scale = max(2.0, scale)

        if let cgImage = renderer.cgImage {
            let pointSize = NSSize(
                width: ceil(CGFloat(cgImage.width) / renderer.scale),
                height: ceil(CGFloat(cgImage.height) / renderer.scale)
            )
            let image = NSImage(cgImage: cgImage, size: pointSize)
            image.isTemplate = false
            button.image = image
            statusItem.length = NSStatusItem.variableLength
        }
    }

    @objc private func handleStatusClick(_ sender: NSStatusBarButton) {
        let event = NSApp.currentEvent
        let isRightClick = event?.type == .rightMouseUp
            || (event?.modifierFlags.contains(.control) == true)

        if isRightClick {
            closePopover()
            showContextMenu(anchor: sender)
            return
        }

        if popover.isShown {
            closePopover()
        } else {
            openPopover(anchor: sender)
        }
    }

    private func openPopover(anchor: NSStatusBarButton) {
        if let hostingController = popover.contentViewController {
            hostingController.view.layoutSubtreeIfNeeded()
            let size = hostingController.view.fittingSize
            if size.width > 0 && size.height > 0 {
                popover.contentSize = NSSize(width: 372, height: min(size.height, 720))
            }
        }
        popover.show(relativeTo: anchor.bounds, of: anchor, preferredEdge: .minY)
        popover.contentViewController?.view.window?.makeKey()

        eventMonitor = NSEvent.addGlobalMonitorForEvents(
            matching: [.leftMouseDown, .rightMouseDown]
        ) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.closePopover()
            }
        }
    }

    private func closePopover() {
        if popover.isShown {
            popover.performClose(nil)
        }
        if let eventMonitor {
            NSEvent.removeMonitor(eventMonitor)
            self.eventMonitor = nil
        }
    }

    func popoverDidClose(_ notification: Notification) {
        store.clearPairingTicket()
        store.showingDevices = false
        store.showingToolOrder = false
        if let eventMonitor {
            NSEvent.removeMonitor(eventMonitor)
            self.eventMonitor = nil
        }
    }

    private func showContextMenu(anchor: NSStatusBarButton) {
        let menu = NSMenu()
        let refreshItem = NSMenuItem(title: "Refresh Now", action: #selector(refreshAction), keyEquivalent: "r")
        refreshItem.target = self
        menu.addItem(refreshItem)

        let copyItem = NSMenuItem(title: "Copy JSON", action: #selector(copyAction), keyEquivalent: "c")
        copyItem.target = self
        menu.addItem(copyItem)

        let revealItem = NSMenuItem(title: "Reveal Cache File", action: #selector(revealAction), keyEquivalent: "")
        revealItem.target = self
        menu.addItem(revealItem)

        let devicesItem = NSMenuItem(title: "Mobile Devices…", action: #selector(devicesAction), keyEquivalent: "")
        devicesItem.target = self
        menu.addItem(devicesItem)

        let orderItem = NSMenuItem(title: "Reorder Tools…", action: #selector(reorderAction), keyEquivalent: "")
        orderItem.target = self
        menu.addItem(orderItem)

        let loginItem = NSMenuItem(title: "Launch at Login", action: #selector(toggleLoginAction), keyEquivalent: "")
        loginItem.target = self
        loginItem.state = store.launchAtLogin ? .on : .off
        menu.addItem(loginItem)

        menu.addItem(.separator())

        let quitItem = NSMenuItem(title: "Quit Crossby Usage", action: #selector(quitAction), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)

        statusItem.menu = menu
        anchor.performClick(nil)
        statusItem.menu = nil
    }

    @objc private func refreshAction() {
        store.refresh()
    }

    @objc private func copyAction() {
        store.copyJSON()
    }

    @objc private func revealAction() {
        store.revealCacheFile()
    }

    @objc private func devicesAction() {
        store.showingToolOrder = false
        store.showingDevices = true
        if let button = statusItem.button, !popover.isShown {
            openPopover(anchor: button)
        }
    }

    @objc private func reorderAction() {
        store.showingDevices = false
        store.showingToolOrder = true
        if let button = statusItem.button, !popover.isShown {
            openPopover(anchor: button)
        }
    }

    @objc private func toggleLoginAction() {
        store.setLaunchAtLogin(!store.launchAtLogin)
    }

    @objc private func quitAction() {
        NSApp.terminate(nil)
    }
}
