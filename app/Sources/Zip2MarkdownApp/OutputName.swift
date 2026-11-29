import Foundation

/// Which input a merged result is named after. Kept apart from the app's state so it
/// can be tested on its own; the engine's `paths.largest_input` follows the same rule.
enum OutputName {
    private static let keys: Set<URLResourceKey> = [.isDirectoryKey, .isRegularFileKey, .fileSizeKey]

    /// Bytes an input brings in: a file's size (a ZIP counts as itself), or everything
    /// inside a folder, hidden files and folders left out like the conversion does.
    static func size(of url: URL) -> Int64 {
        guard let values = try? url.resourceValues(forKeys: keys) else { return 0 }
        guard values.isDirectory == true else { return Int64(values.fileSize ?? 0) }
        guard let files = FileManager.default.enumerator(
            at: url, includingPropertiesForKeys: Array(keys), options: [.skipsHiddenFiles]) else { return 0 }
        var total: Int64 = 0
        for case let file as URL in files {
            if let v = try? file.resourceValues(forKeys: keys), v.isRegularFile == true {
                total += Int64(v.fileSize ?? 0)
            }
        }
        return total
    }

    /// The largest input; on a tie the one earlier in the list.
    static func largest(_ inputs: [URL], size: (URL) -> Int64 = size(of:)) -> URL? {
        var best: (url: URL, bytes: Int64)?
        for url in inputs {
            let bytes = size(url)
            if best == nil || bytes > best!.bytes { best = (url, bytes) }
        }
        return best?.url
    }
}
