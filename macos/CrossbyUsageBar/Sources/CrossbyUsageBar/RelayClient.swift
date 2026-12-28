import AppKit
import CoreImage
import CoreImage.CIFilterBuiltins
import Foundation
import Security
import SwiftUI

enum KeychainStore {
    private static let service = "io.crossby.usagebar.relay"
    private static let account = "admin_token"

    static func readToken() -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess, let data = result as? Data else {
            return nil
        }
        return String(data: data, encoding: .utf8)
    }

    @discardableResult
    static func saveToken(_ token: String) -> Bool {
        let data = Data(token.utf8)
        let matchQuery: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        let attributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        ]
        let updateStatus = SecItemUpdate(matchQuery as CFDictionary, attributes as CFDictionary)
        if updateStatus == errSecSuccess {
            return true
        }
        var addQuery = matchQuery
        addQuery[kSecValueData as String] = data
        addQuery[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        return SecItemAdd(addQuery as CFDictionary, nil) == errSecSuccess
    }

    static func deleteToken() {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
    }
}

struct PairedDevice: Codable, Sendable, Equatable, Identifiable {
    let id: String
    let label: String
    let createdAt: String
    let lastSeenAt: String?

    enum CodingKeys: String, CodingKey {
        case id
        case label
        case createdAt = "created_at"
        case lastSeenAt = "last_seen_at"
    }

    var lastSeenDate: Date? {
        DateParsing.parseISO8601(lastSeenAt ?? createdAt)
    }
}

struct DevicesResponse: Codable, Sendable {
    let devices: [PairedDevice]
}

struct PairingTicket: Codable, Sendable, Equatable {
    let code: String
    let expiresAt: String
    let pairPath: String
    let pairURL: String

    enum CodingKeys: String, CodingKey {
        case code
        case expiresAt = "expires_at"
        case pairPath = "pair_path"
        case pairURL = "pair_url"
    }

    var expirationDate: Date? {
        DateParsing.parseISO8601(expiresAt)
    }
}

enum RelayClientError: LocalizedError, Sendable {
    case invalidURL
    case unauthorized
    case httpError(Int, String)
    case network(String)
    case invalidResponse

    var errorDescription: String? {
        switch self {
        case .invalidURL:
            return "Enter an https:// relay URL (http:// is allowed only for localhost)."
        case .unauthorized:
            return "Relay rejected the admin token."
        case .httpError(let code, let message):
            return message.isEmpty ? "Relay returned HTTP \(code)." : message
        case .network(let message):
            return message
        case .invalidResponse:
            return "Unexpected response from relay."
        }
    }
}

struct RelayClient: Sendable {
    let baseURL: URL
    let adminToken: String

    static func validateBaseURL(_ raw: String) -> URL? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              let components = URLComponents(string: trimmed),
              let scheme = components.scheme?.lowercased(),
              let host = components.host?.lowercased(),
              !host.isEmpty else {
            return nil
        }
        let isLocalhost = host == "localhost" || host == "127.0.0.1"
        guard scheme == "https" || (scheme == "http" && isLocalhost) else {
            return nil
        }
        var clean = components
        clean.query = nil
        clean.fragment = nil
        if clean.path.hasSuffix("/") {
            while clean.path.hasSuffix("/") {
                clean.path.removeLast()
            }
        }
        return clean.url
    }

    private func makeRequest(path: String, method: String, body: Data? = nil) -> URLRequest {
        let endpoint = baseURL.appendingPathComponent(path.trimmingCharacters(in: CharacterSet(charactersIn: "/")))
        var request = URLRequest(url: endpoint)
        request.httpMethod = method
        request.timeoutInterval = 15
        request.cachePolicy = .reloadIgnoringLocalCacheData
        request.setValue("Bearer \(adminToken)", forHTTPHeaderField: "Authorization")
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        return request
    }

    private func perform(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await URLSession.shared.data(for: request)
        } catch {
            throw RelayClientError.network(error.localizedDescription)
        }
        guard let http = response as? HTTPURLResponse else {
            throw RelayClientError.invalidResponse
        }
        if http.statusCode == 401 {
            throw RelayClientError.unauthorized
        }
        guard (200...299).contains(http.statusCode) else {
            let message = (try? JSONDecoder().decode([String: String].self, from: data))?["error"] ?? ""
            throw RelayClientError.httpError(http.statusCode, message)
        }
        return (data, http)
    }

    func pushSnapshot(payload: Data) async throws {
        let request = makeRequest(path: "v1/usage", method: "PUT", body: payload)
        _ = try await perform(request)
    }

    func listDevices() async throws -> [PairedDevice] {
        let request = makeRequest(path: "v1/devices", method: "GET")
        let (data, _) = try await perform(request)
        guard let decoded = try? JSONDecoder().decode(DevicesResponse.self, from: data) else {
            throw RelayClientError.invalidResponse
        }
        return decoded.devices
    }

    func createPairingTicket(label: String? = nil) async throws -> PairingTicket {
        let body: Data
        if let label, !label.isEmpty {
            body = (try? JSONEncoder().encode(["label": label])) ?? Data("{}".utf8)
        } else {
            body = Data("{}".utf8)
        }
        let request = makeRequest(path: "v1/pair", method: "POST", body: body)
        let (data, _) = try await perform(request)
        guard let ticket = try? JSONDecoder().decode(PairingTicket.self, from: data) else {
            throw RelayClientError.invalidResponse
        }
        return ticket
    }

    func revokeDevice(id: String) async throws {
        let escaped = id.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? id
        let request = makeRequest(path: "v1/devices/\(escaped)", method: "DELETE")
        _ = try await perform(request)
    }
}

struct QRCodeView: View {
    let text: String
    var size: CGFloat = 156

    var body: some View {
        Group {
            if let image = generateQRCode(from: text) {
                Image(nsImage: image)
                    .interpolation(.none)
                    .resizable()
                    .scaledToFit()
                    .frame(width: size, height: size)
            } else {
                Image(systemName: "qrcode")
                    .font(.system(size: 40))
                    .foregroundStyle(.secondary)
                    .frame(width: size, height: size)
            }
        }
        .padding(12)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(Color.white)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(Color.black.opacity(0.08), lineWidth: 0.75)
        )
    }

    private func generateQRCode(from string: String) -> NSImage? {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(string.utf8)
        filter.correctionLevel = "M"
        guard let outputImage = filter.outputImage else { return nil }
        let context = CIContext()
        let scaled = outputImage.transformed(by: CGAffineTransform(scaleX: 8, y: 8))
        guard let cgImage = context.createCGImage(scaled, from: scaled.extent) else { return nil }
        return NSImage(cgImage: cgImage, size: NSSize(width: cgImage.width, height: cgImage.height))
    }
}
