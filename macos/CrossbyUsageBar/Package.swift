// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "CrossbyUsageBar",
    platforms: [
        .macOS(.v14)
    ],
    products: [
        .executable(name: "CrossbyUsageBar", targets: ["CrossbyUsageBar"])
    ],
    targets: [
        .executableTarget(
            name: "CrossbyUsageBar",
            path: "Sources/CrossbyUsageBar",
            linkerSettings: [
                .linkedFramework("AppKit"),
                .linkedFramework("CoreImage"),
                .linkedFramework("Security"),
                .linkedFramework("SwiftUI"),
                .linkedFramework("ServiceManagement")
            ]
        )
    ]
)
