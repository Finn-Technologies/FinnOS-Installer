import Foundation

/// What `finn-mac-install --inspect --json` reports.
public struct Inspection: Decodable, Sendable {
    public struct Host: Decodable, Sendable {
        public let arch: String
        public let model: String
        public let cpuBrand: String
        public let memoryGib: Double?
        public let macosVersion: String
        public let filevaultEnabled: Bool?
    }

    public struct Board: Decodable, Sendable {
        public let name: String
        public let deviceTree: String?
        public let supportTier: String
        public let notes: String
    }

    public struct Storage: Decodable, Sendable {
        public let minFinnosTotalGib: Double
        public let safeResizeBudgetGib: Double
        public let stubGib: Double
    }

    public struct Preflight: Decodable, Sendable {
        public let errors: [String]
        public let warnings: [String]
    }

    public let host: Host
    public let boardSupport: Board
    public let storage: Storage
    public let preflight: Preflight

    /// The board part of the device tree, such as "j713". The engine names release files after it.
    public var boardSlug: String? {
        boardSupport.deviceTree?.split(separator: "-", maxSplits: 1).last.map(String.init)
    }
}

/// What `finn-mac-install --plan --json` reports.
public struct Plan: Decodable, Sendable {
    public let valid: Bool
    public let errors: [String]
    public let warnings: [String]
    public let requestedFinnosGib: Double
    public let stubGib: Double
    public let espMib: Int64
    public let rootBytes: Int64
}

public struct Partition: Codable, Equatable, Sendable, Identifiable {
    public enum Kind: String, Codable, Sendable {
        case macos, apple, windows, linux, efi, data, finnos, unknown
    }

    public let id: String
    public let uuid: String?
    public let type: String
    public let offset: Int64?
    public let size: Int64
    public let kind: Kind
    public let name: String
    public let active: Bool

    public init(id: String, uuid: String?, type: String, offset: Int64?, size: Int64, kind: Kind, name: String,
                active: Bool) {
        (self.id, self.uuid, self.type, self.offset) = (id, uuid, type, offset)
        (self.size, self.kind, self.name, self.active) = (size, kind, name, active)
    }

    public var kindName: String {
        switch kind {
        case .macos: active ? "macOS" : "Another macOS"
        case .apple: "Apple system partition"
        case .windows: "Windows"
        case .linux: "Linux"
        case .efi: "EFI system partition"
        case .data: "Data"
        case .finnos: "FinnOS"
        case .unknown: type.isEmpty ? "Unknown" : "Unknown (\(type))"
        }
    }

    public var symbol: String {
        switch kind {
        case .macos: "macwindow"
        case .apple: "gearshape"
        case .windows: "pc"
        case .linux: "terminal"
        case .efi: "power"
        case .data: "externaldrive"
        case .finnos: "internaldrive"
        case .unknown: "questionmark.square.dashed"
        }
    }
}

/// The internal drive, as `finn_mac_setup.py layout` describes it.
public struct DiskLayout: Decodable, Sendable {
    public let disk: String?
    public let name: String?
    public let size: Int64?
    public let free: Int64?
    public let shrinkable: Int64?
    public let partitions: [Partition]
    public let problems: [String]
    public let otherMacos: [String]

    public var macOS: Partition? { partitions.first(where: \.active) }

    /// Systems and data that setup leaves alone. Apple's own partitions are not worth a row each.
    public var others: [Partition] { partitions.filter { !$0.active && $0.kind != .apple } }

    /// The bar in disk order, with gaps, showing the layout after FinnOS takes its share.
    public func segments(finnOS: Int64) -> [DiskSegment] {
        var result: [DiskSegment] = []
        var end: Int64 = 0
        func gap(until start: Int64) {
            if start - end > 1_000_000_000 {
                result.append(DiskSegment(id: "free-\(end)", name: "Free", kind: .free, size: start - end))
            }
        }
        for partition in partitions {
            guard let offset = partition.offset else { continue }
            gap(until: offset)
            end = offset + partition.size
            guard partition.active else {
                result.append(DiskSegment(id: partition.id, name: partition.name, kind: .partition(partition.kind),
                                          size: partition.size))
                continue
            }
            result.append(DiskSegment(id: partition.id, name: "macOS", kind: .running,
                                      size: partition.size - finnOS))
            if finnOS > 0 { result.append(DiskSegment(id: "finnos", name: "FinnOS", kind: .chosen, size: finnOS)) }
        }
        gap(until: size ?? end)
        return result
    }
}

public struct DiskSegment: Identifiable, Equatable, Sendable {
    public enum Kind: Equatable, Sendable { case running, partition(Partition.Kind), chosen, free }

    public let id: String
    public let name: String
    public let kind: Kind
    public let size: Int64
}

/// The root-owned record of a setup.
public struct SetupRecord: Decodable, Sendable {
    public enum Phase: String, Decodable, Sendable { case installing, staged, failed, installed }

    public let phase: Phase
    public let message: String?
    public let staged: Double?
    public let finished: Bool?
}

/// What setup reported after the restart. Intel Macs only.
public struct HandoffResult: Decodable, Equatable, Sendable {
    public let status: String
    public let message: String
    public let warning: String

    public init(status: String, message: String, warning: String) {
        (self.status, self.message, self.warning) = (status, message, warning)
    }
}

public struct SetupReport: Decodable, Sendable {
    public let state: SetupRecord?
    public let result: HandoffResult?
    public let running: Bool
    public let layout: DiskLayout
    public let log: String
}

public enum Situation: Equatable, Sendable {
    case notStarted, running, waitingForRestart, unconfirmed, installed, interrupted
    case failed(String)
    /// Setup reported success on an Intel Mac. The setup partition is still there.
    case unfinished(warning: String)

    public init(_ report: SetupReport?, appleSilicon: Bool, started: Date) {
        if !appleSilicon, let record = report?.state, record.phase == .staged || record.phase == .installed,
           report?.running == false {
            switch report?.result?.status {
            case _ where record.phase == .installed: self = record.finished == true ? .installed : .unfinished(warning: "")
            case "success": self = .unfinished(warning: report?.result?.warning ?? "")
            case "failed": self = .failed(report?.result?.message ?? "")
            default: self = .waitingForRestart
            }
            return
        }
        self.init(record: report?.state, running: report?.running ?? false, started: started)
    }

    public init(record: SetupRecord?, running: Bool, started: Date) {
        guard !running else { self = .running; return }
        guard let record else { self = .notStarted; return }
        switch record.phase {
        case .installing: self = .interrupted
        case .failed: self = .failed(record.message ?? "Setup did not say why.")
        case .installed: self = .installed
        case .staged:
            // Only a restart can have led to the Recovery step, and macOS cannot see how that ended.
            let staged = Date(timeIntervalSince1970: record.staged ?? 0)
            self = started > staged ? .unconfirmed : .waitingForRestart
        }
    }
}

public enum Format {
    public static func size(_ bytes: Int64) -> String {
        let value = Double(max(0, bytes))
        if value >= 9.95e9 { return "\(Int((value / 1e9).rounded())) GB" }
        if value >= 0.95e9 { return String(format: "%.1f GB", value / 1e9) }
        return "\(Int((value / 1e6).rounded())) MB"
    }
}

public struct InstallerError: LocalizedError, Equatable {
    public let message: String
    public init(_ message: String) { self.message = message }
    public var errorDescription: String? { message }
}
