import Foundation

public struct Check: Identifiable, Equatable, Sendable {
    public enum Help: Equatable, Sendable { case none, installTools }

    public var id: String { title }
    public let title: String
    public let detail: String
    public let symbol: String
    public let passed: Bool
    public var help = Help.none
}

public struct SpaceLimits: Equatable, Sendable {
    /// Whole gigabytes, the unit the slider moves in.
    public let minimum: Int
    public let maximum: Int

    public var suggested: Int { min(maximum, max(minimum, 52)) }

    public init?(storage: Inspection.Storage, layout: DiskLayout, download: Int64) {
        let gib = Double(1 << 30)
        // The download lands on the same drive before macOS shrinks, along with its unpacked parts.
        var most = storage.safeResizeBudgetGib * gib - Double(download) - 2e9
        if let shrinkable = layout.shrinkable { most = min(most, Double(shrinkable)) }
        minimum = Int((storage.minFinnosTotalGib * gib / 1e9).rounded(.up))
        maximum = Int((most / 1e9).rounded(.down))
        if maximum < minimum { return nil }
    }

    /// The engine works in whole MiB.
    public static func engineSize(_ gigabytes: Int) -> Double {
        (Double(gigabytes) * 1e9 / Double(1 << 20)).rounded(.up) / 1024
    }

    public static func bytes(_ gigabytes: Int) -> Int64 { Int64(gigabytes) * 1_000_000_000 }
}

/// What could be learned about this Mac without the engine.
public struct MacFacts: Sendable {
    public var appleSilicon: Bool
    public var processor: String
    public var hasT2: Bool
    public var memory: Int64
    public var macOSVersion: String
    public var hasTools: Bool
    public var onBattery: Bool

    public init(appleSilicon: Bool, processor: String, hasT2: Bool = false, memory: Int64, macOSVersion: String,
                hasTools: Bool, onBattery: Bool) {
        (self.appleSilicon, self.processor, self.hasT2, self.memory) = (appleSilicon, processor, hasT2, memory)
        (self.macOSVersion, self.hasTools, self.onBattery) = (macOSVersion, hasTools, onBattery)
    }
}

public struct PreflightReport: Sendable {
    public let checks: [Check]
    public let inspection: Inspection?
    public let layout: DiskLayout?
    public let release: MacRelease?
    public let limits: SpaceLimits?
    public let releaseMissing: Bool

    public var canInstall: Bool { checks.allSatisfy(\.passed) && release != nil && limits != nil }

    public init(facts: MacFacts, inspection: Inspection?, layout: DiskLayout?, search: ReleaseSearch,
                t2ImagePublished: Bool = false) {
        var checks: [Check] = []
        var release: MacRelease?
        if case .found(let files) = search { release = files }
        self.release = release
        self.inspection = inspection
        self.layout = layout
        let limits = inspection.flatMap { inspection in
            layout.flatMap { SpaceLimits(storage: inspection.storage, layout: $0, download: release?.downloadSize ?? 0) }
        }
        self.limits = limits
        // Every engine error has to end up in a row, including ones this app has never seen.
        var errors = inspection?.preflight.errors ?? []
        func take(_ prefixes: String...) -> String? {
            guard let index = errors.firstIndex(where: { error in prefixes.contains { error.hasPrefix($0) } })
            else { return nil }
            return errors.remove(at: index)
        }

        if facts.appleSilicon {
            checks.append(Check(title: "Processor", detail: facts.processor, symbol: "cpu", passed: true))
        } else {
            _ = take("Intel Mac")
            let detail = !facts.hasT2
                ? "Intel. This app installs only on Apple silicon. For this Mac, use the FinnOS USB installer."
                : t2ImagePublished
                ? "Intel with a T2 chip. This app installs only on Apple silicon. For this Mac, use the FinnOS T2 image on a USB stick."
                : "Intel with a T2 chip. FinnOS does not publish an image for T2 Macs yet."
            checks.append(Check(title: "Processor", detail: detail, symbol: "cpu", passed: false))
        }

        if facts.appleSilicon {
            checks.append(Self.releaseCheck(search))
        }

        if let inspection, facts.appleSilicon {
            let unknown = take("Missing, unrecognized or conflicting")
            let blocked = take("M6 iMac J833ct")
            let board = inspection.boardSupport
            let detail = unknown != nil ? "FinnOS does not know this Mac (\(inspection.host.model))."
                : blocked != nil ? "FinnOS cannot use the internal drive of \(board.name) yet."
                : "\(board.name). \(Self.tier(board.supportTier))"
            checks.append(Check(title: "Mac model", detail: detail, symbol: "laptopcomputer",
                                passed: unknown == nil && blocked == nil))
        }

        checks.append(Check(
            title: "Memory", detail: "\(facts.memory >> 30) GB", symbol: "memorychip", passed: facts.memory >= 4 << 30))

        let version = take("macOS ", "This board requires macOS", "Could not determine macOS version")
        checks.append(Check(title: "macOS version", detail: version.map { "\(facts.macOSVersion). \($0)" } ?? facts.macOSVersion,
                            symbol: "macwindow", passed: version == nil))

        if facts.appleSilicon {
            checks.append(Check(
                title: "Command Line Tools",
                detail: facts.hasTools ? "Installed"
                    : "Setup needs Apple's Command Line Tools. The remaining checks run after you install them.",
                symbol: "hammer", passed: facts.hasTools, help: facts.hasTools ? .none : .installTools))
        }

        if let inspection, facts.appleSilicon {
            let detail = switch inspection.host.filevaultEnabled {
            case true?: "On. It stays on for macOS."
            case false?: "Off"
            case nil: "Unknown. Setup does not change it."
            }
            checks.append(Check(title: "FileVault", detail: detail, symbol: "lock", passed: true))
        }

        checks.append(Check(title: "Power", detail: facts.onBattery ? "Connect the power adapter." : "Connected",
                            symbol: "powerplug", passed: !facts.onBattery))

        if let inspection, let layout, facts.appleSilicon {
            let short = take("Safe resize budget")
            let missing = take("No primary macOS")
            let free = Format.size(layout.free ?? 0)
            let least = Format.size(Int64((inspection.storage.minFinnosTotalGib + 40) * Double(1 << 30))
                                    + (release?.downloadSize ?? 0) + 2_000_000_000)
            let enough = short == nil && missing == nil && limits != nil
            checks.append(Check(
                title: "macOS drive",
                detail: enough ? "\(free) free" : missing != nil ? "macOS could not be found on the internal drive."
                    : "\(free) free. Setup needs about \(least): space for FinnOS and 43 GB that stays free for macOS.",
                symbol: "internaldrive", passed: enough))

            let existing = layout.partitions.contains { $0.kind == .finnos }
            let problem = layout.problems.first ?? (existing ? "This drive already has FinnOS partitions." : nil)
            checks.append(Check(
                title: "Disk layout", detail: problem.map { $0 + " Setup will not guess." } ?? Self.neighbours(layout),
                symbol: "square.split.2x1", passed: problem == nil))
        }

        for error in errors {
            checks.append(Check(title: "FinnOS engine", detail: error, symbol: "exclamationmark.triangle", passed: false))
        }
        self.checks = checks
        if case .missing = search, facts.appleSilicon { releaseMissing = true } else { releaseMissing = false }
    }

    private static func releaseCheck(_ search: ReleaseSearch) -> Check {
        let (detail, passed) = switch search {
        case .found(let release):
            ("\(release.tag) (\(Format.size(release.downloadSize)) download)", true)
        case .missing(let latest):
            ("\(latest) has no files for Apple silicon yet. FinnOS can be installed here once they are published.", false)
        case .unreachable(let reason):
            ("The list of releases could not be loaded. \(reason)", false)
        }
        return Check(title: "FinnOS release", detail: detail, symbol: "shippingbox", passed: passed)
    }

    private static func tier(_ tier: String) -> String {
        switch tier {
        case "Experimental": "FinnOS support is experimental."
        case "Beta": "FinnOS support is in beta."
        default: "Not yet verified on a physical Mac."
        }
    }

    private static func neighbours(_ layout: DiskLayout) -> String {
        let names = layout.otherMacos + layout.others.filter { $0.kind != .efi }.map(\.name)
        guard !names.isEmpty else { return "Only macOS" }
        return "\(ListFormatter.localizedString(byJoining: names)) \(names.count == 1 ? "stays" : "stay") as \(names.count == 1 ? "it is" : "they are")."
    }
}
