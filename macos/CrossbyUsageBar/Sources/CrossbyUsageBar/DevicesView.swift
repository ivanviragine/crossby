import AppKit
import SwiftUI

struct DevicesView: View {
    @ObservedObject var store: UsageStore
    var onBack: () -> Void

    @State private var urlDraft = ""
    @State private var tokenDraft = ""
    @State private var isSaving = false
    @State private var setupError: String?
    @State private var copiedLink = false

    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        let dark = colorScheme == .dark
        TimelineView(.periodic(from: .now, by: 1)) { context in
            VStack(spacing: 0) {
                header(dark: dark)
                    .padding(.horizontal, 14)
                    .padding(.top, 11)
                    .padding(.bottom, 8)

                Divider().opacity(dark ? 0.35 : 0.6)

                ScrollView(.vertical, showsIndicators: false) {
                    VStack(spacing: 9) {
                        if store.isRelayConfigured {
                            configuredContent(now: context.date, dark: dark)
                        } else {
                            setupContent(dark: dark)
                        }
                    }
                    .padding(.horizontal, 11)
                    .padding(.vertical, 10)
                }
                .frame(maxHeight: 540)
            }
        }
        .onAppear {
            urlDraft = store.relayURLString
            if store.isRelayConfigured {
                store.refreshDevices()
            }
        }
    }

    private func header(dark: Bool) -> some View {
        HStack(spacing: 8) {
            Button(action: {
                store.clearPairingTicket()
                onBack()
            }) {
                Image(systemName: "chevron.left")
                    .font(.system(size: 12, weight: .bold))
                    .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                    .frame(width: 24, height: 24)
                    .background(
                        Circle().fill(dark ? Color.white.opacity(0.10) : Color.black.opacity(0.06))
                    )
            }
            .buttonStyle(.plain)

            Text("Mobile Devices")
                .font(.system(size: 13.5, weight: .bold, design: .rounded))
                .foregroundStyle(UsagePalette.primaryInk(dark: dark))

            Spacer()

            if store.isRelayConfigured {
                Button(action: { store.syncRelayNow() }) {
                    Group {
                        if store.isSyncingRelay {
                            ProgressView()
                                .controlSize(.small)
                                .scaleEffect(0.75)
                        } else {
                            Image(systemName: "arrow.triangle.2.circlepath")
                                .font(.system(size: 11.5, weight: .semibold))
                                .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                        }
                    }
                    .frame(width: 24, height: 24)
                    .background(
                        Circle().fill(dark ? Color.white.opacity(0.10) : Color.black.opacity(0.06))
                    )
                }
                .buttonStyle(.plain)
                .help("Push latest snapshot to relay now")
                .disabled(store.isSyncingRelay)
            }
        }
    }

    private func setupContent(dark: Bool) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Connect your self-hosted Cloudflare Worker relay so phones can read usage without opening any ports on this Mac.")
                .font(.system(size: 11.5, weight: .medium))
                .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
                .fixedSize(horizontal: false, vertical: true)

            VStack(alignment: .leading, spacing: 4) {
                Text("RELAY URL")
                    .font(.system(size: 9.5, weight: .bold))
                    .tracking(0.5)
                    .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
                TextField("https://crossby-usage-relay.example.workers.dev", text: $urlDraft)
                    .textFieldStyle(.roundedBorder)
                    .font(.system(size: 12))
            }

            VStack(alignment: .leading, spacing: 4) {
                Text("ADMIN TOKEN")
                    .font(.system(size: 9.5, weight: .bold))
                    .tracking(0.5)
                    .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
                SecureField("Stored securely in macOS Keychain", text: $tokenDraft)
                    .textFieldStyle(.roundedBorder)
                    .font(.system(size: 12))
            }

            if let setupError {
                Text(setupError)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(UsagePalette.statusColor(for: 96, dark: dark))
            }

            Button {
                isSaving = true
                setupError = nil
                let urlValue = urlDraft
                let tokenValue = tokenDraft
                Task {
                    let err = await store.configureRelay(urlString: urlValue, token: tokenValue)
                    isSaving = false
                    if let err {
                        setupError = err
                    } else {
                        tokenDraft = ""
                    }
                }
            } label: {
                HStack(spacing: 6) {
                    if isSaving {
                        ProgressView().controlSize(.small).scaleEffect(0.75)
                    }
                    Text(isSaving ? "Connecting…" : "Save & Sync")
                        .font(.system(size: 12, weight: .bold))
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 6.5)
                .foregroundStyle(.white)
                .background(
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .fill(dark ? Color(hex: 0x3B82F6) : Color(hex: 0x0F172A))
                )
            }
            .buttonStyle(.plain)
            .disabled(isSaving || urlDraft.trimmingCharacters(in: .whitespaces).isEmpty || tokenDraft.isEmpty)
        }
        .padding(12)
        .background(cardBackground(dark: dark))
        .overlay(cardBorder(dark: dark))
    }

    @ViewBuilder
    private func configuredContent(now: Date, dark: Bool) -> some View {
        // Relay status card
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Circle()
                    .fill(
                        store.lastSyncError != nil
                            ? UsagePalette.statusColor(for: 92, dark: dark)
                            : UsagePalette.statusColor(for: 10, dark: dark, includeHealthy: true)
                    )
                    .frame(width: 7, height: 7)
                Text(relayHostLabel)
                    .font(.system(size: 12, weight: .bold))
                    .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                    .lineLimit(1)
                Spacer()
                Button("Disconnect") {
                    store.disconnectRelay()
                }
                .font(.system(size: 10.5, weight: .semibold))
                .foregroundStyle(UsagePalette.statusColor(for: 96, dark: dark))
                .buttonStyle(.plain)
            }

            if let syncError = store.lastSyncError {
                Text(syncError)
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(UsagePalette.statusColor(for: 92, dark: dark))
                    .lineLimit(2)
            } else if let syncedAt = store.lastSyncedAt {
                Text("Last synced \(DateParsing.relativeAge(of: syncedAt, from: now))")
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
            } else {
                Text("Ready to sync snapshots")
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
            }
        }
        .padding(11)
        .background(cardBackground(dark: dark))
        .overlay(cardBorder(dark: dark))

        // QR pairing card
        if let ticket = store.activePairing {
            let expired = (ticket.expirationDate ?? .distantPast) <= now
            VStack(spacing: 8) {
                if expired {
                    Text("Pairing code expired.")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(UsagePalette.statusColor(for: 92, dark: dark))
                    Button("Generate new QR") {
                        store.createPairingTicket()
                    }
                    .buttonStyle(.plain)
                    .font(.system(size: 11.5, weight: .bold))
                    .foregroundStyle(UsagePalette.brandColor(for: "antigravity-cli", dark: dark))
                } else {
                    QRCodeView(text: ticket.pairURL, size: 148)
                    if let exp = ticket.expirationDate {
                        Text("Scan with iPhone or Android · expires \(DateParsing.relativeFuture(to: exp, from: now))")
                            .font(.system(size: 10.5, weight: .medium))
                            .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
                            .multilineTextAlignment(.center)
                    }
                    HStack(spacing: 8) {
                        Button(copiedLink ? "Copied Link" : "Copy Link") {
                            let pb = NSPasteboard.general
                            pb.clearContents()
                            pb.setString(ticket.pairURL, forType: .string)
                            copiedLink = true
                            Task {
                                try? await Task.sleep(for: .seconds(1.8))
                                copiedLink = false
                            }
                        }
                        .font(.system(size: 11, weight: .semibold))
                        .padding(.horizontal, 10)
                        .padding(.vertical, 4.5)
                        .background(RoundedRectangle(cornerRadius: 7).fill(dark ? Color.white.opacity(0.10) : Color.black.opacity(0.06)))
                        .buttonStyle(.plain)

                        Button("Close") {
                            store.clearPairingTicket()
                        }
                        .font(.system(size: 11, weight: .semibold))
                        .padding(.horizontal, 10)
                        .padding(.vertical, 4.5)
                        .background(RoundedRectangle(cornerRadius: 7).fill(dark ? Color.white.opacity(0.10) : Color.black.opacity(0.06)))
                        .buttonStyle(.plain)
                    }
                    .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                }
            }
            .frame(maxWidth: .infinity)
            .padding(12)
            .background(cardBackground(dark: dark))
            .overlay(cardBorder(dark: dark))
        } else {
            Button {
                store.createPairingTicket()
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "qrcode")
                        .font(.system(size: 12, weight: .semibold))
                    Text("Pair Phone or Tablet")
                        .font(.system(size: 12, weight: .bold))
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 7.5)
                .foregroundStyle(.white)
                .background(
                    RoundedRectangle(cornerRadius: 9, style: .continuous)
                        .fill(dark ? Color(hex: 0x3B82F6) : Color(hex: 0x0F172A))
                )
            }
            .buttonStyle(.plain)
        }

        if let pairingError = store.pairingError {
            Text(pairingError)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(UsagePalette.statusColor(for: 96, dark: dark))
        }

        // Connected devices list
        VStack(alignment: .leading, spacing: 7) {
            Text("CONNECTED DEVICES")
                .font(.system(size: 9.5, weight: .bold))
                .tracking(0.6)
                .foregroundStyle(UsagePalette.secondaryInk(dark: dark))

            if store.devices.isEmpty {
                Text("No devices paired yet.")
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
            } else {
                ForEach(store.devices) { device in
                    HStack(spacing: 8) {
                        Image(systemName: iconName(for: device.label))
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                            .frame(width: 18)

                        VStack(alignment: .leading, spacing: 1) {
                            Text(device.label)
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(UsagePalette.primaryInk(dark: dark))
                            if let seen = device.lastSeenDate {
                                Text("Last seen \(DateParsing.relativeAge(of: seen, from: now))")
                                    .font(.system(size: 10, weight: .medium))
                                    .foregroundStyle(UsagePalette.secondaryInk(dark: dark))
                            }
                        }

                        Spacer()

                        Button("Revoke") {
                            store.revokeDevice(id: device.id)
                        }
                        .font(.system(size: 10.5, weight: .bold))
                        .foregroundStyle(UsagePalette.statusColor(for: 96, dark: dark))
                        .padding(.horizontal, 7)
                        .padding(.vertical, 3)
                        .background(
                            Capsule(style: .continuous)
                                .fill(dark ? Color(hex: 0x7F1D1D).opacity(0.45) : Color(hex: 0xFEE2E2))
                        )
                        .buttonStyle(.plain)
                    }
                }
            }
        }
        .padding(11)
        .background(cardBackground(dark: dark))
        .overlay(cardBorder(dark: dark))
    }

    private var relayHostLabel: String {
        URL(string: store.relayURLString)?.host ?? store.relayURLString
    }

    private func iconName(for label: String) -> String {
        let lower = label.lowercased()
        if lower.contains("ipad") || lower.contains("tablet") {
            return "ipad"
        }
        if lower.contains("mac") || lower.contains("laptop") {
            return "laptopcomputer"
        }
        return "iphone"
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
