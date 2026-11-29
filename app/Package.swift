// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "Zip2Markdown",
    // macOS 13 for Intel Macs (iMac 2017 tops out at Ventura). Newer Vision APIs are
    // picked at run time with #available, so Apple Silicon on macOS 26 keeps the best OCR.
    platforms: [.macOS("13.0")],
    targets: [
        // Native SwiftUI desktop app (drag & drop ZIP -> one Markdown file).
        .executableTarget(
            name: "Zip2MarkdownApp",
            path: "Sources/Zip2MarkdownApp"
        ),
        // Small CLI around Apple Vision OCR, used by the Python engine.
        .executableTarget(
            name: "ocr-helper",
            path: "Sources/OCRHelper"
        ),
    ]
)
