import Foundation
import InstallerCore

/// What the pages learn about this Mac.
protocol Host: Sendable {
    func facts() async -> MacFacts
    func report() async throws -> SetupReport
    func inspect() async throws -> Inspection
    func plan(sizeGiB: Double) async throws -> Plan
    func releases() async throws -> [GitHubRelease]
    var startTime: Date { get }
}

struct LiveHost: Host {
    let tools: Tools

    func facts() async -> MacFacts { await .current() }
    func report() async throws -> SetupReport { try await tools.report() }
    func inspect() async throws -> Inspection { try await tools.inspect() }
    func plan(sizeGiB: Double) async throws -> Plan { try await tools.plan(sizeGiB: sizeGiB) }
    var startTime: Date { MacFacts.startTime }

    func releases() async throws -> [GitHubRelease] {
        var request = URLRequest(url: GitHubRelease.list, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20)
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        let (data, response) = try await URLSession.shared.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard ![403, 429].contains(status) else {
            throw InstallerError("GitHub allows only a few requests per hour from one network. Try again later.")
        }
        guard status == 200 else { throw InstallerError("GitHub answered with status \(status). Try again later.") }
        return try GitHubRelease.decode(data)
    }
}

#if DEBUG
/// A made-up Mac for screenshots. Debug builds only, and it can never install.
struct FixtureHost: Host {
    let folder: URL
    let tools: Tools

    private func read<T: Decodable>(_ name: String, as type: T.Type) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(type, from: Data(contentsOf: folder.appending(path: name)))
    }

    func facts() async -> MacFacts {
        struct Intel: Decodable { let chip: SecurityChip; let security: StartupSecurity }
        if let intel = try? read("intel.json", as: Intel.self) {
            return MacFacts(appleSilicon: false, processor: intel.chip == .t2 ? "Intel Core i5-1030NG7" : "Intel Core i5-7360U", chip: intel.chip,
                            memory: 8 << 30, macOSVersion: intel.chip == .t2 ? "15.7" : "13.7", hasTools: true, onBattery: false,
                            startupSecurity: intel.security)
        }
        return MacFacts(appleSilicon: true, processor: "Apple M4", memory: 16 << 30, macOSVersion: "26.2", hasTools: true,
                 onBattery: false)
    }

    func report() async throws -> SetupReport { try read("report.json", as: SetupReport.self) }
    func inspect() async throws -> Inspection { try await tools.inspect() }
    func plan(sizeGiB: Double) async throws -> Plan { try await tools.plan(sizeGiB: sizeGiB) }
    func releases() async throws -> [GitHubRelease] {
        try GitHubRelease.decode(Data(contentsOf: folder.appending(path: "releases.json")))
    }
    var startTime: Date { .distantPast }
}
#endif
