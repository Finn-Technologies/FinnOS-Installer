// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "FinnOSInstaller",
    platforms: [.macOS("13.5")],
    targets: [
        .target(name: "InstallerCore"),
        .executableTarget(name: "FinnOSInstaller", dependencies: ["InstallerCore"]),
        .testTarget(name: "InstallerCoreTests", dependencies: ["InstallerCore"]),
    ]
)
