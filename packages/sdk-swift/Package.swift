// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "lengeas-sdk-swift",
    products: [
        .library(name: "LenGeasSdk", targets: ["LenGeasSdk"]),
        .executable(name: "LenGeasConformance", targets: ["LenGeasConformance"]),
    ],
    targets: [
        .target(name: "LenGeasSdk"),
        .executableTarget(
            name: "LenGeasConformance",
            dependencies: ["LenGeasSdk"]
        ),
    ]
)
