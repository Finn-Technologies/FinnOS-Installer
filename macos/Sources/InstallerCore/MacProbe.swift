import Foundation
import IOKit.ps

extension MacFacts {
    /// Reads this Mac. Changes nothing.
    public static func current() async -> MacFacts {
        var brand = [CChar](repeating: 0, count: 256), size = brand.count
        sysctlbyname("machdep.cpu.brand_string", &brand, &size, nil, 0)
        let silicon = flag("hw.optional.arm64")
        let version = ProcessInfo.processInfo.operatingSystemVersion
        let chip = silicon ? SecurityChip.none : SecurityChip(report: await bridge("-json"), model: model)
        let security = chip == .t2 ? await bridge().map { String(decoding: $0.output, as: UTF8.self) } ?? "" : ""
        return MacFacts(
            appleSilicon: silicon, processor: String(cString: brand),
            chip: chip, memory: Int64(ProcessInfo.processInfo.physicalMemory),
            macOSVersion: "\(version.majorVersion).\(version.minorVersion)" + (version.patchVersion > 0 ? ".\(version.patchVersion)" : ""),
            hasTools: await hasTools(), onBattery: IOPSGetProvidingPowerSourceType(nil).map {
                $0.takeUnretainedValue() as String == kIOPSBatteryPowerValue
            } ?? false, startupSecurity: StartupSecurity(profile: security))
    }

    public static var startTime: Date {
        var value = timeval(), size = MemoryLayout<timeval>.size
        sysctlbyname("kern.boottime", &value, &size, nil, 0)
        return Date(timeIntervalSince1970: Double(value.tv_sec))
    }

    private static var model: String {
        var name = [CChar](repeating: 0, count: 256), size = name.count
        return sysctlbyname("hw.model", &name, &size, nil, 0) == 0 ? String(cString: name) : ""
    }

    private static func flag(_ name: String) -> Bool {
        var value: Int32 = 0, size = MemoryLayout<Int32>.size
        return sysctlbyname(name, &value, &size, nil, 0) == 0 && value == 1
    }

    /// Asks before running python3, because without the tools that opens Apple's own install prompt.
    static func hasTools() async -> Bool {
        guard let path = try? await Command.run("/usr/bin/xcode-select", ["-p"]), path.status == 0 else { return false }
        for tool in ["python3", "swiftc"] {
            guard let found = try? await Command.run("/usr/bin/xcrun", ["--find", tool]), found.status == 0
            else { return false }
        }
        return true
    }

    private static func bridge(_ options: String...) async -> CommandResult? {
        try? await Command.run("/usr/sbin/system_profiler", ["SPiBridgeDataType"] + options, environment: ["LANG": "C"])
    }
}
