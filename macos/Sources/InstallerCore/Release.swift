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

/// The FinnOS image an Intel Mac starts once to install from.
public struct IntelImage: Equatable, Sendable {
    public let tag: String
    public let name: String
    public let size: Int64
    /// Nil if the release publishes it in a file of its own.
    public let sha256: String?
    public let isT2: Bool

    /// The setup files on the disk follow this image, so another version needs a new app.
    public static let generic = IntelImage(
        tag: "v0.0.3", name: "finnos-v0.0.3-x86_64.iso", size: 2_121_531_392,
        sha256: "61b0a6bf42ab337ccbbbcf4a0385f5ba6a37a23c6e4fb6e3836772e4e7aa2129", isT2: false)

    public var url: URL {
        URL(string: "https://github.com/Finn-Technologies/FinnOS/releases/download/\(tag)/\(name)")!
    }

    /// The newest release with a T2 image and its checksum.
    public static func t2(in releases: [GitHubRelease]) -> IntelImage? {
        for release in releases where !release.draft && !release.prerelease {
            for asset in release.assets where asset.size > 0 && asset.name.wholeMatch(of: #/finnos-[A-Za-z0-9._-]*x86_64-t2\.iso/#) != nil {
                guard release.assets.contains(where: { $0.name == asset.name + ".sha256" && $0.size > 0 }) else { continue }
                return IntelImage(tag: release.tagName, name: asset.name, size: asset.size, sha256: nil, isT2: true)
            }
        }
        return nil
    }
}

public enum ReleaseSearch: Equatable, Sendable {
    case found(MacRelease)
    case intel(IntelImage)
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

    public init(t2 releases: [GitHubRelease]) {
        self = IntelImage.t2(in: releases).map { .intel($0) }
            ?? .missing(latest: Self.latest(releases.filter { !$0.draft && !$0.prerelease }))
    }
}
