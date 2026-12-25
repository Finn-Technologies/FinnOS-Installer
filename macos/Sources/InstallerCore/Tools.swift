import Foundation

/// Where the engine and its helpers are inside the app.
public struct ToolPaths: Sendable {
    public var python = "/usr/bin/python3"
    public let engineFolder: URL
    public let zstd: URL
    /// A synthetic Mac for the engine. Set only in debug builds and tests.
    public var mockHost: URL?

    public init(engineFolder: URL, zstd: URL, mockHost: URL? = nil) {
        (self.engineFolder, self.zstd, self.mockHost) = (engineFolder, zstd, mockHost)
    }

    var setup: String { engineFolder.appending(path: "finn_mac_setup.py").path }
    var engine: String { engineFolder.appending(path: "run_engine.py").path }
    var firmware: String { engineFolder.appending(path: "FinnOS/tools/finn-apple-firmware").path }
}

private struct Failure: Decodable { let error: String }

public struct Tools: Sendable {
    public let paths: ToolPaths
    public init(_ paths: ToolPaths) { self.paths = paths }

    public func inspect() async throws -> Inspection { try await engine(["--inspect", "--json"]) }

    public func plan(sizeGiB: Double) async throws -> Plan {
        try await engine(["--plan", "--json", "--size-gb", "\(sizeGiB)"])
    }

    public func report() async throws -> SetupReport { try await setup(["status"]) }

    /// The engine exits with 1 when a check fails, but still prints its report.
    func engine<T: Decodable>(_ arguments: [String]) async throws -> T {
        let host = paths.mockHost.map { ["--mock-host", $0.path] } ?? []
        return try Self.decode(await run([paths.engine] + arguments + host))
    }

    func setup<T: Decodable>(_ arguments: [String]) async throws -> T {
        try Self.decode(await run([paths.setup] + arguments))
    }

    func run(_ arguments: [String]) async throws -> CommandResult {
        try await Command.run(paths.python, ["-I", "-B"] + arguments, environment: [
            "PATH": "\(paths.zstd.deletingLastPathComponent().path):/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": NSHomeDirectory(), "TMPDIR": NSTemporaryDirectory(), "LANG": "en_US.UTF-8",
        ])
    }

    static func decode<T: Decodable>(_ result: CommandResult) throws -> T {
        if let failure = try? JSONDecoder().decode(Failure.self, from: result.output) {
            throw InstallerError(failure.error)
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        do {
            return try decoder.decode(T.self, from: result.output)
        } catch {
            let detail = result.errorText.split(separator: "\n").last.map(String.init)
            throw InstallerError(detail ?? "The FinnOS engine gave an unexpected answer.")
        }
    }
}

public struct CommandResult: Sendable {
    public let status: Int32
    public let output: Data
    public let errorText: String
}

public enum Command {
    /// Runs a program. Cancelling the task terminates it.
    public static func run(_ program: String, _ arguments: [String], environment: [String: String]? = nil)
        async throws -> CommandResult {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: program)
        process.arguments = arguments
        if let environment { process.environment = environment }
        process.standardInput = FileHandle.nullDevice
        let output = Pipe(), errors = Pipe()
        process.standardOutput = output
        process.standardError = errors
        let box = UncheckedBox(process)
        // waitUntilExit can miss the end of a process that another thread started.
        let (exits, exit) = AsyncStream<Void>.makeStream()
        process.terminationHandler = { _ in exit.finish() }
        return try await withTaskCancellationHandler {
            try Task.checkCancellation()
            try process.run()
            async let data = read(output)
            async let text = read(errors)
            let result = await (data, text)
            for await _ in exits {}
            process.waitUntilExit()
            try Task.checkCancellation()
            return CommandResult(status: process.terminationStatus, output: result.0,
                                 errorText: String(decoding: result.1, as: UTF8.self))
        } onCancel: {
            if box.value.isRunning { box.value.terminate() }
        }
    }

    private static func read(_ pipe: Pipe) async -> Data {
        let box = UncheckedBox(pipe)
        return await Task.detached { box.value.fileHandleForReading.readDataToEndOfFile() }.value
    }

    private struct UncheckedBox<T>: @unchecked Sendable {
        let value: T
        init(_ value: T) { self.value = value }
    }
}
