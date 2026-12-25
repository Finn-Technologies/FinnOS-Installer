import Foundation

/// The files of one FinnOS release that fit this Mac.
public struct MacRelease: Equatable, Sendable {
    public let tag: String
    /// The board in the file names: this Mac's own, or "generic".
    public let slug: String
    public let rootfs: String
    public let rootfsSize: Int64
    public let bundle: String
    public let bundleSize: Int64

    public var downloadSize: Int64 { rootfsSize + bundleSize }
}

public enum ReleaseSearch: Equatable, Sendable {
    case found(MacRelease)
    /// No release has the files. Carries the newest FinnOS version.
    case missing(latest: String)
    case unreachable(String)
}

public struct GitHubRelease: Decodable, Sendable {
    public struct Asset: Decodable, Sendable {
        public let name: String
        public let size: Int64
    }

    public let tagName: String
    public let draft: Bool
    public let prerelease: Bool
    public let assets: [Asset]

    public static let list = URL(
        string: "https://api.github.com/repos/Finn-Technologies/FinnOS/releases?per_page=100")!

    public static func decode(_ data: Data) throws -> [GitHubRelease] {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode([GitHubRelease].self, from: data)
    }

    func files(for slug: String) -> MacRelease? {
        // The engine needs all three and picks them by these names.
        let rootfs = "finnos-apple-silicon-\(slug)-rootfs.img.zst", bundle = "m1n1-bundle-\(slug).tar.zst"
        guard assets.contains(where: { $0.name == "SHA256SUMS" && $0.size > 0 }),
              let root = assets.first(where: { $0.name == rootfs && $0.size > 0 }),
              let boot = assets.first(where: { $0.name == bundle && $0.size > 0 }) else { return nil }
        return MacRelease(tag: tagName, slug: slug, rootfs: rootfs, rootfsSize: root.size, bundle: bundle,
                          bundleSize: boot.size)
    }
}

extension ReleaseSearch {
    /// Releases arrive newest first. Apple silicon files can be in a release of their own.
    public init(releases: [GitHubRelease], board: String) {
        let published = releases.filter { !$0.draft && !$0.prerelease }
        for release in published {
            for slug in [board, "generic"] {
                if let files = release.files(for: slug) { self = .found(files); return }
            }
        }
        self = .missing(latest: Self.latest(published))
    }

    public static func latest(_ releases: [GitHubRelease]) -> String {
        releases.first { $0.tagName.range(of: #"^v[0-9]"#, options: .regularExpression) != nil }?.tagName ?? "FinnOS"
    }

    public static func hasT2Image(_ releases: [GitHubRelease]) -> Bool {
        releases.contains { !$0.draft && $0.assets.contains { $0.name.contains("x86_64-t2") && $0.name.hasSuffix(".iso") } }
    }
}
