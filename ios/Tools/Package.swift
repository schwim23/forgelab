// swift-tools-version: 5.10
// Only here to pin the API client generator. ../generate-api.sh runs it.
import PackageDescription

let package = Package(
    name: "Tools",
    platforms: [.macOS(.v13)],
    dependencies: [.package(url: "https://github.com/apple/swift-openapi-generator", from: "1.10.0")],
    targets: [.target(name: "Tools")]
)
