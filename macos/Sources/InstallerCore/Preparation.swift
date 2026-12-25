import CryptoKit
import Foundation

/// Everything the engine needs before the disk changes. Runs without administrator rights.
public struct Preparation: Sendable {
    public struct Files: Sendable {
        public let rootfs: URL
        public let bundle: URL
        public let bundleDigest: String
        public let stub: URL
        public let firmware: URL
    }

    public enum Progress: Equatable, Sendable {
        case downloading(received: Int64, total: Int64)
        case checking
        case convertingFirmware
        case fetchingStartupFiles

        public var text: String {
            switch self {
            case .downloading(let received, let total): "\(Format.size(received)) of \(Format.size(total))"
            case .checking: "Checking the files"
            case .convertingFirmware: "Preparing device files from this Mac"
            case .fetchingStartupFiles: "Loading startup files from Apple"
            }
        }
    }

    public let tools: Tools
    public let folder: URL

    public init(tools: Tools, folder: URL) { (self.tools, self.folder) = (tools, folder) }

    public func run(_ release: MacRelease, board: String, progress: @escaping @Sendable (Progress) -> Void)
        async throws -> Files {
        try? FileManager.default.removeItem(at: folder)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        do {
            return try await prepare(release, board: board, progress: progress)
        } catch {
            try? FileManager.default.removeItem(at: folder)
            throw error
        }
    }

    private func prepare(_ release: MacRelease, board: String, progress: @escaping @Sendable (Progress) -> Void)
        async throws -> Files {
        let rootfs = folder.appending(path: release.rootfs), archive = folder.appending(path: release.bundle)
        let meter = Task {
            // The engine does not report download progress, so measure its files.
            while !Task.isCancelled {
                let received = [rootfs, archive].map(Self.received).reduce(0, +)
                progress(.downloading(received: received, total: release.downloadSize))
                try? await Task.sleep(for: .milliseconds(500))
            }
        }
        defer { meter.cancel() }
        let fetched: Fetched = try await tools.engine(
            ["--fetch-release", folder.path, "--release-tag", release.tag, "--board", release.slug, "--json"])
        meter.cancel()
        guard fetched.verified, let digest = fetched.artifacts.first(where: { $0.role == "m1n1-bundle" })?.sha256
        else { throw InstallerError("The download could not be verified.") }

        progress(.checking)
        let unpacked: Unpacked = try await tools.setup(["unpack", archive.path, folder.appending(path: "bundle").path])
        let check: BundleCheck = try await tools.engine(
            ["--check-bundle", unpacked.folder, "--board", board, "--rootfs-image", rootfs.path])
        guard check.ok else { throw InstallerError("FinnOS does not fit this Mac: \(check.error ?? "unknown reason").") }

        progress(.convertingFirmware)
        let firmware = folder.appending(path: "firmware")
        try await convertFirmware(bundle: unpacked.folder, into: firmware)

        progress(.fetchingStartupFiles)
        let stub: Stub = try await tools.engine(["--prepare-stub", folder.path, "--json"])
        return Files(rootfs: rootfs, bundle: archive, bundleDigest: digest,
                     stub: URL(fileURLWithPath: stub.stubDir), firmware: firmware)
    }

    private func convertFirmware(bundle: String, into destination: URL) async throws {
        // The converter names the exact Aurora sources it accepts and checks their digest.
        let script = try String(contentsOfFile: tools.paths.firmware, encoding: .utf8)
        guard let match = script.firstMatch(of: #/CONVERSION = "([0-9a-f]{40})"/#) else {
            throw InstallerError("The firmware converter does not name its sources.")
        }
        let url = URL(string: "https://github.com/aurora-silicon/aurora-installer/archive/\(match.1).tar.gz")!
        let (file, response) = try await URLSession.shared.download(from: url)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else {
            throw InstallerError("The firmware converter could not be downloaded.")
        }
        let sources = folder.appending(path: "aurora")
        try FileManager.default.createDirectory(at: sources, withIntermediateDirectories: true)
        let unpack = try await Command.run(
            "/usr/bin/tar", ["-xf", file.path, "-C", sources.path, "--strip-components", "1"])
        try? FileManager.default.removeItem(at: file)
        guard unpack.status == 0 else { throw InstallerError("The firmware converter could not be unpacked.") }
        let result = try await tools.run(
            [tools.paths.firmware, "--bundle", bundle, "--aurora-source", sources.path, "--out-dir", destination.path])
        guard result.status == 0 else {
            throw InstallerError(result.errorText.split(separator: "\n").last.map(String.init)
                ?? "The device files of this Mac could not be converted.")
        }
    }

    private static func received(_ file: URL) -> Int64 {
        for path in [file.path, file.path + ".part"] {
            if let size = try? FileManager.default.attributesOfItem(atPath: path)[.size] as? Int64 { return size }
        }
        return 0
    }

    private struct Fetched: Decodable {
        struct Artifact: Decodable { let role: String; let sha256: String }
        let verified: Bool
        let artifacts: [Artifact]
    }

    private struct Unpacked: Decodable { let folder: String }
    private struct Stub: Decodable { let stubDir: String }

    struct BundleCheck: Decodable { let ok: Bool; let error: String? }
}
