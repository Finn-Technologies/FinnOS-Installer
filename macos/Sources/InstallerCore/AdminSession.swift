import CryptoKit
import Darwin
import Foundation
import Security

/// Runs `finn_mac_setup.py` as an administrator after macOS asks for permission.
public struct AdminSession: Sendable {
    public static let data = URL(fileURLWithPath: "/Library/Application Support/FinnOS Installer")

    public enum Event: Equatable, Sendable {
        case checking, committed, password
        case step(Int)
    }

    public struct Outcome: Decodable, Sendable {
        public let ok: Bool
        public let changed: Bool?
        public let cancelled: Bool?
        public let message: String?
        /// FinnOS may work, so removing it needs a yes first.
        public var unconfirmed: Bool?
        /// FinnOS was removed, but macOS cannot remove its entry in the firmware of an Intel Mac.
        public var entryLeft: Bool?

        static func decode(_ line: Data) throws -> Outcome {
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            return try decoder.decode(Outcome.self, from: line)
        }
    }

    public struct Request: Encodable, Sendable {
        public var user = NSUserName()
        public var layout: [LayoutEntry]?
        public var sizeGib: Double?
        public var rootfs: String?
        public var bundle: String?
        public var bundleSha256: String?
        public var stub: String?
        public var sizeBytes: Int64?
        public var image: String?
        public var imageSha256: String?
        public var firmware: String?
        public var cancel: String?
        public var answers: String?
        public var confirmed: Bool?
        public init() {}
    }

    /// Encodes the way `finn_mac_setup.fingerprint` compares: [uuid, type, offset, size].
    public struct LayoutEntry: Encodable, Sendable {
        let partition: Partition
        public init(_ partition: Partition) { self.partition = partition }
        public func encode(to encoder: Encoder) throws {
            var values = encoder.unkeyedContainer()
            try values.encode(partition.uuid)
            try values.encode(partition.type)
            try values.encode(partition.offset)
            try values.encode(partition.size)
        }
    }

    public let paths: ToolPaths
    public init(paths: ToolPaths) { self.paths = paths }

    public func run(_ action: String, _ request: Request, prompt: String,
                    onEvent: @escaping @Sendable (Event) -> Void) async throws -> Outcome {
        try Self.checkSignature()
        let command = try shellCommand(action, request)
        let follower = EventFollower(file: Self.data.appending(path: "events.jsonl"))
        let watch = Task {
            while !Task.isCancelled {
                follower.read().forEach(onEvent)
                try? await Task.sleep(for: .milliseconds(200))
            }
        }
        defer { watch.cancel() }
        // Cancelling must never kill this command halfway, so it runs outside the caller's task.
        let result = try await Task.detached {
            try await Command.run("/usr/bin/osascript", [
                "-e", "on run argv",
                "-e", "do shell script (item 1 of argv) with prompt (item 2 of argv) with administrator privileges",
                "-e", "end run", command, prompt,
            ])
        }.value
        follower.read().forEach(onEvent)
        if result.status != 0 {
            if result.errorText.contains("(-128)") { return Outcome(ok: false, changed: false, cancelled: true, message: nil) }
            throw InstallerError(result.errorText.trimmingCharacters(in: .whitespacesAndNewlines))
        }
        return try Self.outcome(result.output)
    }

    static func outcome(_ output: Data) throws -> Outcome {
        let last = String(decoding: output, as: UTF8.self).split(whereSeparator: \.isNewline).last ?? ""
        do {
            return try Outcome.decode(Data(last.utf8))
        } catch {
            throw InstallerError("Setup ended without a result. Open the app again to see what it left.")
        }
    }

    /// Copies the tools to a folder only root can write and compares them with this app before running them.
    func shellCommand(_ action: String, _ request: Request) throws -> String {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let payload = try encoder.encode(request).base64EncodedString()
        let manifest = Data(try digests().utf8).base64EncodedString()
        return """
        set -e; umask 077; d=$(/usr/bin/mktemp -d /private/var/root/finnos-app.XXXXXX); \
        trap '/bin/rm -rf "$d"' EXIT; /bin/cp -R \(Self.quote(paths.engineFolder.path + "/.")) "$d"; \
        /bin/mkdir -p "$d/bin"; /bin/cp \(Self.quote(paths.zstd.path)) "$d/bin/zstd"; cd "$d"; \
        printf %s '\(manifest)' | /usr/bin/base64 -D > "$d/manifest"; \
        /usr/bin/shasum -a 256 -c "$d/manifest" >/dev/null; \
        /usr/bin/python3 -I -B "$d/finn_mac_setup.py" \(action) '\(payload)'
        """
    }

    func digests() throws -> String {
        let root = paths.engineFolder.resolvingSymlinksInPath()
        guard let files = FileManager.default.enumerator(at: root, includingPropertiesForKeys: [.isRegularFileKey])
        else { throw InstallerError("The FinnOS engine is missing from this app.") }
        var lines: [String] = []
        for case let file as URL in files {
            guard try file.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile == true else { continue }
            let path = file.resolvingSymlinksInPath().path.dropFirst(root.path.count + 1)
            lines.append("\(try Self.digest(file))  \(path)")
        }
        lines.append("\(try Self.digest(paths.zstd))  bin/zstd")
        return lines.sorted().joined(separator: "\n") + "\n"
    }

    private static func digest(_ file: URL) throws -> String {
        SHA256.hash(data: try Data(contentsOf: file, options: .mappedIfSafe)).map { String(format: "%02x", $0) }.joined()
    }

    static func quote(_ text: String) -> String { "'" + text.replacingOccurrences(of: "'", with: #"'\''"#) + "'" }

    private static func checkSignature() throws {
        var code: SecStaticCode?
        let flags = SecCSFlags(rawValue: kSecCSCheckAllArchitectures | kSecCSStrictValidate)
        guard SecStaticCodeCreateWithPath(Bundle.main.bundleURL as CFURL, [], &code) == errSecSuccess, let code,
              SecStaticCodeCheckValidity(code, flags, nil) == errSecSuccess else {
            throw InstallerError("This copy of FinnOS Installer is damaged. Download it again.")
        }
    }
}

/// Reads new lines from the progress file, ignoring one left by an earlier setup.
final class EventFollower: @unchecked Sendable {
    private let file: URL
    private let stale: UInt64?
    private var offset: UInt64 = 0
    private var rest = Data()
    private let lock = NSLock()

    init(file: URL, attach: Bool = false) {
        self.file = file
        stale = attach ? nil : Self.identity(file)
    }

    private static func identity(_ file: URL) -> UInt64? {
        (try? FileManager.default.attributesOfItem(atPath: file.path))?[.systemFileNumber] as? UInt64
    }

    func read() -> [AdminSession.Event] {
        lock.lock()
        defer { lock.unlock() }
        guard let identity = Self.identity(file), identity != stale,
              let handle = try? FileHandle(forReadingFrom: file) else { return [] }
        defer { try? handle.close() }
        try? handle.seek(toOffset: offset)
        let data = (try? handle.readToEnd()) ?? Data()
        offset += UInt64(data.count)
        rest += data
        guard let end = rest.lastIndex(of: UInt8(ascii: "\n")) else { return [] }
        let lines = rest[rest.startIndex..<end].split(separator: UInt8(ascii: "\n"))
        rest = Data(rest[rest.index(after: end)...])
        return lines.compactMap(Self.parse)
    }

    static func parse(_ line: Data) -> AdminSession.Event? {
        struct Raw: Decodable { let event: String; let step: Int? }
        guard let raw = try? JSONDecoder().decode(Raw.self, from: line) else { return nil }
        switch raw.event {
        case "checking": return .checking
        case "committed": return .committed
        case "password": return .password
        case "step": return raw.step.map { .step($0) }
        default: return nil
        }
    }
}

/// Follows a setup that another copy of the app started.
public final class RunningSetup: Sendable {
    private let follower = EventFollower(file: AdminSession.data.appending(path: "events.jsonl"), attach: true)
    public init() {}
    public func events() -> [AdminSession.Event] { follower.read() }
}

/// Passes a password to setup without putting it on disk or in a process list.
public struct PasswordPipe: Sendable {
    public let path: String

    public init(folder: URL) throws {
        path = folder.appending(path: "answers").path
        unlink(path)
        guard mkfifo(path, 0o600) == 0 else { throw InstallerError("The password prompt could not be prepared.") }
    }

    /// The pipe of a setup that is still running.
    public init(existing folder: URL) { path = folder.appending(path: "answers").path }

    public func send(_ password: String) async throws {
        let path = path
        try await Task.detached {
            // Without a reader this fails at once instead of waiting forever.
            let descriptor = open(path, O_WRONLY | O_NONBLOCK)
            guard descriptor >= 0 else { throw InstallerError("Setup is no longer waiting for a password.") }
            defer { close(descriptor) }
            let line = Array((password.replacingOccurrences(of: "\n", with: "") + "\n").utf8)
            guard write(descriptor, line, line.count) == line.count else {
                throw InstallerError("The password could not be passed on.")
            }
        }.value
    }
}
