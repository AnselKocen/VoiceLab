import Foundation

/// Public apps carry immutable code in Resources and keep downloads/user data
/// outside the signed app, including when opened from /Applications.
struct RuntimeLocation {
    let root: URL
    let publicPayload: URL?

    static func resolve(environment: [String: String], resourceURL: URL?, bundleURL: URL,
                        currentDirectory: String, applicationSupport: URL) -> RuntimeLocation {
        if let value = environment["VOICELAB_ROOT"], !value.isEmpty {
            return RuntimeLocation(root: URL(fileURLWithPath: value, isDirectory: true), publicPayload: nil)
        }
        if let resources = resourceURL,
           FileManager.default.fileExists(atPath: resources.appendingPathComponent("PublicBundle.json").path) {
            return RuntimeLocation(root: applicationSupport.appendingPathComponent("VoiceLab", isDirectory: true),
                                   publicPayload: resources.appendingPathComponent("Payload", isDirectory: true))
        }
        if let resources = resourceURL,
           let value = try? String(contentsOf: resources.appendingPathComponent("ProjectRoot.txt"), encoding: .utf8) {
            let value = value.trimmingCharacters(in: .whitespacesAndNewlines)
            if !value.isEmpty {
                let root = value.hasPrefix("/") ? URL(fileURLWithPath: value, isDirectory: true)
                    : bundleURL.deletingLastPathComponent().appendingPathComponent(value, isDirectory: true)
                return RuntimeLocation(root: root.standardizedFileURL, publicPayload: nil)
            }
        }
        let candidates = [bundleURL.deletingLastPathComponent(), resourceURL,
                          URL(fileURLWithPath: currentDirectory, isDirectory: true)].compactMap { $0 }
        let root = candidates.first {
            FileManager.default.fileExists(atPath: $0.appendingPathComponent("backend/server.py").path)
        } ?? URL(fileURLWithPath: currentDirectory, isDirectory: true)
        return RuntimeLocation(root: root, publicPayload: nil)
    }

    func preparePublicPayload() throws {
        guard let payload = publicPayload else { return }
        let manifest = try JSONDecoder().decode(PayloadManifest.self,
            from: Data(contentsOf: payload.appendingPathComponent("manifest.json")))
        let manager = FileManager.default
        try manager.createDirectory(at: root, withIntermediateDirectories: true)
        for relativePath in manifest.files {
            let parts = relativePath.split(separator: "/", omittingEmptySubsequences: false)
            guard !parts.isEmpty, parts.allSatisfy({ !$0.isEmpty && $0 != "." && $0 != ".." && !$0.hasPrefix(".") }) else {
                throw NSError(domain: "VoiceLab", code: 1,
                    userInfo: [NSLocalizedDescriptionKey: "公开应用资源清单损坏，请重新下载安装包。"])
            }
            let source = payload.appendingPathComponent(relativePath)
            let destination = root.appendingPathComponent(relativePath)
            if !manager.contentsEqual(atPath: source.path, andPath: destination.path) {
                try manager.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
                // Atomic replacement avoids half-written backend files after an interrupted update.
                try Data(contentsOf: source).write(to: destination, options: .atomic)
            }
            if relativePath == "bootstrap/uv" {
                try manager.setAttributes([.posixPermissions: 0o755], ofItemAtPath: destination.path)
            }
        }
    }

    private struct PayloadManifest: Decodable { let files: [String] }
}
