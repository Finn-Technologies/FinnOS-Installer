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

    /// An Intel Mac needs no Apple startup files, but lends setup some space.
    public init?(intel layout: DiskLayout, download: Int64) {
        guard let shrinkable = layout.shrinkable, let free = layout.free else { return nil }
        let most = Double(min(shrinkable, free - 10_000_000_000) - Self.borrowed - download) - 1e9
        minimum = 22
        maximum = Int((most / 1e9).rounded(.down))
        if maximum < minimum { return nil }
    }

    /// The setup partition of an Intel Mac, until FinnOS is installed.
    public static let borrowed: Int64 = 3 << 30

    public static func bytes(_ gigabytes: Int) -> Int64 { Int64(gigabytes) * 1_000_000_000 }
}

/// What could be learned about this Mac without the engine.
public struct MacFacts: Sendable {
    public var appleSilicon: Bool
    public var processor: String
    public var chip: SecurityChip
    public var hasT2: Bool { chip == .t2 }
    public var memory: Int64
    public var macOSVersion: String
    public var hasTools: Bool
    public var onBattery: Bool
    /// Only Macs with a T2 chip have this setting.
    public var startupSecurity: StartupSecurity

    public init(appleSilicon: Bool, processor: String, chip: SecurityChip = .unknown, memory: Int64, macOSVersion: String,
                hasTools: Bool, onBattery: Bool, startupSecurity: StartupSecurity = .unknown) {
        (self.appleSilicon, self.processor, self.chip, self.memory) = (appleSilicon, processor, chip, memory)
        (self.macOSVersion, self.hasTools, self.onBattery) = (macOSVersion, hasTools, onBattery)
        self.startupSecurity = startupSecurity
    }
}

/// The chip in an Intel Mac that decides which FinnOS image fits.
public enum SecurityChip: String, Decodable, Sendable {
    case t2, none, unknown

    /// The models in support.apple.com/103265. The list is complete, because Apple makes no new Intel Macs.
    static let t2Models: Set = [
        "MacBookAir8,1", "MacBookAir8,2", "MacBookAir9,1", "MacBookPro15,1", "MacBookPro15,2",
        "MacBookPro15,3", "MacBookPro15,4", "MacBookPro16,1", "MacBookPro16,2", "MacBookPro16,3",
        "MacBookPro16,4", "Macmini8,1", "iMac20,1", "iMac20,2", "iMacPro1,1", "MacPro7,1",
    ]

    /// Reads `system_profiler SPiBridgeDataType -json`. Only a report that could be read counts as proof of a Mac
    /// without a T2 chip. The setup tool asks again before it changes the disk.
    public init(report: CommandResult?, model: String) {
        if Self.t2Models.contains(model) { self = .t2; return }
        guard let report, report.status == 0, !model.isEmpty,
              let json = try? JSONSerialization.jsonObject(with: report.output) as? [String: Any],
              let chips = json["SPiBridgeDataType"] as? [[String: Any]]
        else { self = .unknown; return }
        let texts = chips.map { $0.values.compactMap { $0 as? String }.joined(separator: " ") }
        if texts.contains(where: { $0.contains(#/\bT2\b|\biBridge2,/#) }) {
            self = .t2
        } else {
            self = texts.allSatisfy { $0.contains(#/\bT1\b|\biBridge1,/#) } ? .none : .unknown
        }
    }
}

public enum StartupSecurity: String, Decodable, Sendable {
    case full, medium, off, unknown

    /// Reads the "Secure Boot" line of `system_profiler SPiBridgeDataType`.
    public init(profile: String) {
        let line = profile.split(separator: "\n").first { $0.lowercased().contains("secure boot") }?.lowercased() ?? ""
        self = line.contains("full") ? .full : line.contains("medium") ? .medium : line.contains("no security") ? .off : .unknown
    }

    var blocks: Bool { self == .full || self == .medium }

    var name: String {
        switch self {
        case .full: "Full Security"
        case .medium: "Medium Security"
        case .off: "No Security"
        case .unknown: "Unknown"
        }
    }
}

public struct PreflightReport: Sendable {
    public let checks: [Check]
    public let inspection: Inspection?
    public let layout: DiskLayout?
    public let release: MacRelease?
    public let limits: SpaceLimits?
    public let releaseMissing: Bool
    public let image: IntelImage?
    public let hasT2: Bool
    /// The owner has to change startup security in Recovery first. Only worth showing if there is an image to start.
    public let needsSecuritySteps: Bool

    public var canInstall: Bool { checks.allSatisfy(\.passed) && (release != nil || image != nil) && limits != nil }
    public var version: String? { release?.tag ?? image?.tag }
    public var downloadSize: Int64 { release?.downloadSize ?? image?.size ?? 0 }

    public init(facts: MacFacts, inspection: Inspection?, layout: DiskLayout?, search: ReleaseSearch) {
        if facts.appleSilicon {
            self.init(appleSilicon: facts, inspection: inspection, layout: layout, search: search)
        } else {
            self.init(intel: facts, layout: layout, search: search)
        }
    }

    private init(appleSilicon facts: MacFacts, inspection: Inspection?, layout: DiskLayout?, search: ReleaseSearch) {
        (image, hasT2, needsSecuritySteps) = (nil, false, false)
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

        checks.append(Check(title: "Processor", detail: facts.processor, symbol: "cpu", passed: true))
        checks.append(Self.releaseCheck(search, files: "files for Apple silicon"))

        if let inspection {
            let unknown = take("Missing, unrecognized or conflicting")
            let blocked = take("M6 iMac J833ct")
            let board = inspection.boardSupport
            let detail = unknown != nil ? "FinnOS does not know this Mac (\(inspection.host.model))."
                : blocked != nil ? "FinnOS cannot use the internal drive of \(board.name) yet."
                : "\(board.name). \(Self.tier(board.supportTier))"
            checks.append(Check(title: "Mac model", detail: detail, symbol: "laptopcomputer",
                                passed: unknown == nil && blocked == nil))
        }

        checks.append(Self.memory(facts))

        let version = take("macOS ", "This board requires macOS", "Could not determine macOS version")
        checks.append(Check(title: "macOS version", detail: version.map { "\(facts.macOSVersion). \($0)" } ?? facts.macOSVersion,
                            symbol: "macwindow", passed: version == nil))

        checks.append(Self.commandLineTools(facts))

        if let inspection {
            let detail = switch inspection.host.filevaultEnabled {
            case true?: "On. It stays on for macOS."
            case false?: "Off"
            case nil: "Unknown. Setup does not change it."
            }
            checks.append(Check(title: "FileVault", detail: detail, symbol: "lock", passed: true))
        }

        checks.append(Self.power(facts))

        if let inspection, let layout {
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

            checks.append(Self.diskLayout(layout))
        }

        for error in errors {
            checks.append(Check(title: "FinnOS engine", detail: error, symbol: "exclamationmark.triangle", passed: false))
        }
        self.checks = checks
        if case .missing = search { releaseMissing = true } else { releaseMissing = false }
    }

    private init(intel facts: MacFacts, layout: DiskLayout?, search: ReleaseSearch) {
        var image: IntelImage?
        if case .intel(let found) = search, facts.chip != .unknown { image = found }
        let limits = layout.flatMap { SpaceLimits(intel: $0, download: image?.size ?? 0) }
        var checks = [
            Check(title: "Processor", detail: facts.processor + (facts.hasT2 ? ", with a T2 chip" : ""), symbol: "cpu", passed: true),
            facts.chip == .unknown
                ? Check(title: "T2 chip", detail: "This Mac did not report whether it has a T2 chip. FinnOS needs a different image on Macs that do. Restart the Mac, then check again.",
                        symbol: "lock.shield", passed: false)
                : Self.releaseCheck(search, files: "image for Macs with a T2 chip"),
        ]
        if facts.hasT2 {
            let detail = switch facts.startupSecurity {
            case .off: "No Security"
            case .unknown: "This setting could not be read. FinnOS starts only with No Security."
            default: "\(facts.startupSecurity.name). FinnOS starts only with No Security. You set this in macOS Recovery."
            }
            checks.append(Check(title: "Startup security", detail: detail, symbol: "lock.shield",
                                passed: !facts.startupSecurity.blocks))
        }
        checks += [Self.memory(facts), Check(title: "macOS version", detail: facts.macOSVersion, symbol: "macwindow", passed: true),
                   Self.commandLineTools(facts), Self.power(facts)]
        if let layout {
            let free = Format.size(layout.free ?? 0)
            checks.append(Check(
                title: "macOS drive",
                detail: limits != nil ? "\(free) free"
                    : "\(free) free. macOS can release \(Format.size(layout.shrinkable ?? 0)). Setup needs \(Format.size(28_000_000_000)). Free up space, then try again.",
                symbol: "internaldrive", passed: limits != nil))
            checks.append(Self.diskLayout(layout))
        }
        (self.checks, self.limits, self.layout, self.image) = (checks, limits, layout, image)
        (inspection, release, hasT2) = (nil, nil, facts.hasT2)
        needsSecuritySteps = facts.hasT2 && image != nil && facts.startupSecurity != .off
        if case .missing = search { releaseMissing = true } else { releaseMissing = false }
    }

    private static func memory(_ facts: MacFacts) -> Check {
        Check(title: "Memory", detail: "\(facts.memory >> 30) GB", symbol: "memorychip", passed: facts.memory >= 4 << 30)
    }

    private static func commandLineTools(_ facts: MacFacts) -> Check {
        Check(title: "Command Line Tools",
              detail: facts.hasTools ? "Installed"
                  : "Setup needs Apple's Command Line Tools. The remaining checks run after you install them.",
              symbol: "hammer", passed: facts.hasTools, help: facts.hasTools ? .none : .installTools)
    }

    private static func power(_ facts: MacFacts) -> Check {
        Check(title: "Power", detail: facts.onBattery ? "Connect the power adapter." : "Connected", symbol: "powerplug",
              passed: !facts.onBattery)
    }

    private static func diskLayout(_ layout: DiskLayout) -> Check {
        let existing = layout.partitions.contains { $0.kind == .finnos }
        let problem = layout.problems.first ?? (existing ? "This drive already has FinnOS partitions." : nil)
        return Check(title: "Disk layout", detail: problem ?? neighbours(layout), symbol: "square.split.2x1", passed: problem == nil)
    }

    private static func releaseCheck(_ search: ReleaseSearch, files: String) -> Check {
        let (detail, passed) = switch search {
        case .intel(let image):
            ("\(image.tag) (\(Format.size(image.size)) download)", true)
        case .found(let release):
            ("\(release.tag) (\(Format.size(release.downloadSize)) download)", true)
        case .missing(let latest):
            ("\(latest) has no \(files) yet. FinnOS can be installed here once \(files.hasPrefix("files") ? "they are" : "it is") published.", false)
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
