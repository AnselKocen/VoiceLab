// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "VoiceLab",
    platforms: [.macOS(.v14)],
    products: [.executable(name: "VoiceLab", targets: ["VoiceLab"])],
    targets: [.executableTarget(name: "VoiceLab", path: "Sources/VoiceLab")],
    swiftLanguageModes: [.v5]
)
