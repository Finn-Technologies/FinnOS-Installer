import XCTest
@testable import InstallerCore

final class CoreTests: XCTestCase {
    static let macos = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent()
    private var folder: URL!

    override func setUpWithError() throws {
        folder = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    }

    override func tearDown() { try? FileManager.default.removeItem(at: folder) }

    // MARK: Helpers

    private func fixture(_ changes: [String: Any] = [:]) async throws -> (Inspection, SetupReport, Tools) {
        let made = try await Command.run("/usr/bin/python3", ["-B", Self.macos.appending(path: "Tests/fixtures/make.py").path, folder.path])
        XCTAssertEqual(made.status, 0, made.errorText)
        let host = folder.appending(path: "host.json")
        var values = try JSONSerialization.jsonObject(with: Data(contentsOf: host)) as! [String: Any]
        values.merge(changes) { $1 }
        try JSONSerialization.data(withJSONObject: values).write(to: host)
        // The app's Engine folder, with the pinned engine inside it.
        let engine = folder.appending(path: "Engine")
        try FileManager.default.copyItem(at: Self.macos.appending(path: "Engine"), to: engine)
        try FileManager.default.copyItem(at: Self.macos.appending(path: ".build/FinnOS"), to: engine.appending(path: "FinnOS"))
        let tools = Tools(ToolPaths(engineFolder: engine, zstd: folder.appending(path: "bin/zstd"), mockHost: host))
        let report: SetupReport = try Tools.decode(CommandResult(
            status: 0, output: Data(contentsOf: folder.appending(path: "report.json")), errorText: ""))
        return (try await tools.inspect(), report, tools)
    }

    private func releases(_ name: String) throws -> [GitHubRelease] {
        try GitHubRelease.decode(Data(contentsOf: URL(fileURLWithPath: name, relativeTo: Self.macos)))
    }

    private let facts = MacFacts(appleSilicon: true, processor: "Apple M4", memory: 16 << 30, macOSVersion: "26.2",
                                 hasTools: true, onBattery: false)

    private func release(_ tag: String, _ slug: String, missing: String? = nil, draft: Bool = false, prerelease: Bool = false) -> GitHubRelease {
        let names = ["SHA256SUMS", "finnos-apple-silicon-\(slug)-rootfs.img.zst", "m1n1-bundle-\(slug).tar.zst"]
        return GitHubRelease(tagName: tag, draft: draft, prerelease: prerelease,
                             assets: names.filter { $0 != missing }.map { .init(name: $0, size: 10) })
    }

    // MARK: Releases

    func testCurrentReleaseHasNoMacFiles() throws {
        let current = try releases("Tests/fixtures/releases-v0.0.3.json")
        XCTAssertEqual(ReleaseSearch(releases: current, board: "j713"), .missing(latest: "v0.0.3"))
    }

    func testReleaseNeedsEveryFile() {
        for missing in ["SHA256SUMS", "finnos-apple-silicon-j713-rootfs.img.zst", "m1n1-bundle-j713.tar.zst"] {
            XCTAssertEqual(ReleaseSearch(releases: [release("v1.0", "j713", missing: missing)], board: "j713"), .missing(latest: "v1.0"))
        }
    }

    func testReleaseForThisBoardOrGeneric() {
        func tag(_ releases: [GitHubRelease]) -> String? {
            if case .found(let found) = ReleaseSearch(releases: releases, board: "j713") { return "\(found.tag) \(found.slug)" }
            return nil
        }
        XCTAssertEqual(tag([release("v2", "j704"), release("apple-silicon-generic-9", "generic"), release("v1", "j713")]),
                       "apple-silicon-generic-9 generic")
        XCTAssertNil(tag([release("v2", "j704")]), "Another Mac's files must never be used")
        XCTAssertNil(tag([release("v2", "j713", draft: true), release("v3", "j713", prerelease: true)]))
    }

    // MARK: Checks

    func testReadyMac() async throws {
        let (inspection, setup, tools) = try await fixture()
        let search = ReleaseSearch(releases: try GitHubRelease.decode(Data(contentsOf: folder.appending(path: "releases.json"))),
                                   board: try XCTUnwrap(inspection.boardSlug))
        let report = PreflightReport(facts: facts, inspection: inspection, layout: setup.layout, search: search)
        XCTAssertEqual(report.checks.filter { !$0.passed }, [])
        XCTAssertTrue(report.canInstall)
        let limits = try XCTUnwrap(report.limits)
        for size in [limits.minimum, limits.maximum] {
            let plan = try await tools.plan(sizeGiB: SpaceLimits.engineSize(size))
            XCTAssertTrue(plan.valid, "\(size) GB: \(plan.errors)")
        }
        let beyond = try await tools.plan(sizeGiB: SpaceLimits.engineSize(limits.minimum - 1))
        XCTAssertFalse(beyond.valid)
    }

    func testMissingReleaseBlocks() async throws {
        let (inspection, setup, _) = try await fixture()
        let search = ReleaseSearch(releases: try releases("Tests/fixtures/releases-v0.0.3.json"), board: "j713")
        let report = PreflightReport(facts: facts, inspection: inspection, layout: setup.layout, search: search)
        XCTAssertFalse(report.canInstall)
        XCTAssertTrue(report.releaseMissing)
        XCTAssertEqual(report.checks.filter { !$0.passed }.map(\.title), ["FinnOS release"])
    }

    func testEveryEngineErrorIsShown() async throws {
        let cases: [([String: Any], String)] = [
            (["model": "Mac99,1", "targettype": "J999AP"], "Mac model"), (["targettype": "J833CTAP", "model": "iMac", "macos_version": "27.2"], "Mac model"),
            (["macos_version": "13.4"], "macOS version"), (["free_gb": 60], "macOS drive"),
            (["container_content": "Apple_APFS_Recovery"], "FinnOS engine")]
        for (changes, title) in cases {
            let (inspection, setup, _) = try await fixture(changes)
            let report = PreflightReport(facts: facts, inspection: inspection, layout: setup.layout, search: .missing(latest: "v1"))
            XCTAssertTrue(report.checks.contains { $0.title == title && !$0.passed }, "\(changes)")
            try FileManager.default.removeItem(at: folder.appending(path: "Engine"))
        }
    }

    func testUnknownLayoutBlocks() async throws {
        let (inspection, setup, _) = try await fixture()
        let files = MacRelease(tag: "v1", slug: "j713", rootfs: "", rootfsSize: 1, bundle: "", bundleSize: 1)
        let existing = Partition(id: "disk0s9", uuid: nil, type: "Apple_APFS", offset: 0, size: 1, kind: .finnos, name: "", active: false)
        for layout in [
            DiskLayout(setup.layout, problems: ["disk0s4 is not a partition type this app knows."], partitions: setup.layout.partitions),
            DiskLayout(setup.layout, problems: [], partitions: setup.layout.partitions + [existing]),
        ] {
            let report = PreflightReport(facts: facts, inspection: inspection, layout: layout, search: .found(files))
            XCTAssertEqual(report.checks.filter { !$0.passed }.map(\.title), ["Disk layout"])
            XCTAssertFalse(report.canInstall)
        }
    }

    private func intel(_ t2: Bool = false, security: StartupSecurity = .unknown) -> MacFacts {
        MacFacts(appleSilicon: false, processor: "Intel", chip: t2 ? .t2 : .none, memory: 8 << 30, macOSVersion: "13.7", hasTools: true,
                 onBattery: false, startupSecurity: security)
    }

    private func intelLayout(_ shrinkable: Int64 = 150_000_000_000, problems: [String] = []) -> DiskLayout {
        let macOS = Partition(id: "disk0s2", uuid: "A", type: "Apple_APFS", offset: 0, size: 370_000_000_000, kind: .macos,
                              name: "Macintosh HD", active: true)
        return DiskLayout(disk: "disk0", name: "SSD", size: 500_000_000_000, free: 190_000_000_000, shrinkable: shrinkable,
                          partitions: [macOS], problems: problems, otherMacos: [])
    }

    func testSecurityChip() throws {
        func chip(_ output: String?, status: Int32 = 0, model: String = "MacBookPro14,1") -> SecurityChip {
            SecurityChip(report: output.map { CommandResult(status: status, output: Data($0.utf8), errorText: "") }, model: model)
        }
        func report(_ name: String) -> String { #"{"SPiBridgeDataType": [{"ibridge_model_name": "\#(name)"}]}"# }
        let none = #"{"SPiBridgeDataType": []}"#
        XCTAssertEqual(chip(none), .none)
        XCTAssertEqual(chip(report("Apple T1 Security Chip")), .none)
        XCTAssertEqual(chip(report("Apple T2 Security Chip")), .t2)
        XCTAssertEqual(chip(nil), .unknown, "the command could not run")
        XCTAssertEqual(chip(none, status: 1), .unknown)
        for output in ["", "{}", "Controller:", #"{"SPiBridgeDataType": null}"#, report("Apple T3")] {
            XCTAssertEqual(chip(output), .unknown, output)
        }
        XCTAssertEqual(chip(none, model: ""), .unknown)
        // The model decides when the report is missing or disagrees.
        XCTAssertEqual(chip(nil, model: "MacBookAir9,1"), .t2)
        XCTAssertEqual(chip(none, model: "MacBookAir9,1"), .t2)
        let engine = try String(contentsOfFile: "Engine/finn_intel_setup.py", encoding: .utf8)
        let list = try XCTUnwrap(engine.firstMatch(of: #/T2_MODELS = \{([^}]*)\}/#)).1
        XCTAssertEqual(Set(list.matches(of: #/"([^"]+)"/#).map { String($0.1) }), SecurityChip.t2Models)
    }

    func testUndoOutcome() throws {
        let line = #"{"event": "result", "ok": true, "changed": true, "entry_left": true}"#
        XCTAssertEqual(try AdminSession.Outcome.decode(Data(line.utf8)).entryLeft, true)
    }

    func testUnknownChipBlocks() {
        var facts = intel()
        facts.chip = .unknown
        let report = PreflightReport(facts: facts, inspection: nil, layout: intelLayout(), search: .intel(.generic))
        XCTAssertEqual(report.checks.filter { !$0.passed }.map(\.title), ["T2 chip"])
        XCTAssertFalse(report.canInstall)
        XCTAssertNil(report.image)
    }

    func testIntelMacWithoutT2() {
        let search = ReleaseSearch.intel(.generic)
        let ready = PreflightReport(facts: intel(), inspection: nil, layout: intelLayout(), search: search)
        XCTAssertEqual(ready.checks.filter { !$0.passed }, [])
        XCTAssertTrue(ready.canInstall)
        XCTAssertFalse(ready.needsSecuritySteps)
        // Setup and the download have to fit too.
        XCTAssertEqual(ready.limits?.minimum, 22)
        XCTAssertEqual(ready.limits?.maximum, 143)
        let full = PreflightReport(facts: intel(), inspection: nil, layout: intelLayout(20_000_000_000), search: search)
        XCTAssertEqual(full.checks.filter { !$0.passed }.map(\.title), ["macOS drive"])
        let unknown = PreflightReport(facts: intel(), inspection: nil, layout: intelLayout(problems: ["Why"]), search: search)
        XCTAssertEqual(unknown.checks.filter { !$0.passed }.map(\.detail), ["Why"])
        XCTAssertFalse(unknown.canInstall)
    }

    func testT2MacNeedsItsOwnImage() throws {
        let current = ReleaseSearch(t2: try releases("Tests/fixtures/releases-v0.0.3.json"))
        XCTAssertEqual(current, .missing(latest: "v0.0.3"))
        let blocked = PreflightReport(facts: intel(true, security: .off), inspection: nil, layout: intelLayout(), search: current)
        XCTAssertEqual(blocked.checks.filter { !$0.passed }.map(\.title), ["FinnOS release"])
        XCTAssertTrue(blocked.releaseMissing)
        XCTAssertFalse(blocked.canInstall)

        func published(_ names: String..., draft: Bool = false, prerelease: Bool = false) -> ReleaseSearch {
            ReleaseSearch(t2: [GitHubRelease(tagName: "v1", draft: draft, prerelease: prerelease,
                                             assets: names.map { .init(name: $0, size: 10) })])
        }
        let iso = "finnos-v1-x86_64-t2.iso", sum = iso + ".sha256"
        for search in [published("finnos-v1-x86_64.iso", "finnos-v1-x86_64.iso.sha256"), published(iso), published(iso, sum, draft: true),
                       published(iso, sum, prerelease: true), published("x/../" + iso, "x/../" + sum)] {
            XCTAssertEqual(search, .missing(latest: search == published(iso, sum, draft: true) ? "FinnOS" : "v1"))
        }
        let image = IntelImage(tag: "v1", name: iso, size: 10, sha256: nil, isT2: true)
        XCTAssertEqual(published(iso, sum), .intel(image))
        for (security, allowed) in [(StartupSecurity.off, true), (.unknown, true), (.medium, false), (.full, false)] {
            let report = PreflightReport(facts: intel(true, security: security), inspection: nil, layout: intelLayout(), search: .intel(image))
            XCTAssertEqual(report.canInstall, allowed)
            XCTAssertEqual(report.needsSecuritySteps, security != .off)
        }
    }

    func testStartupSecurity() {
        func read(_ value: String) -> StartupSecurity {
            StartupSecurity(profile: "Controller:\n\n  Model Name: Apple T2 Security Chip\n  Secure Boot: \(value)\n  External Boot: Full\n")
        }
        XCTAssertEqual([read("Full Security"), read("Medium Security"), read("No Security"), read("?")], [.full, .medium, .off, .unknown])
        XCTAssertEqual(StartupSecurity(profile: ""), .unknown)
    }

    func testIntelSituations() {
        func situation(_ phase: SetupRecord.Phase, _ status: String? = nil, finished: Bool? = nil) -> Situation {
            let result = status.map { HandoffResult(status: $0, message: "Why", warning: "Look") }
            let record = SetupRecord(phase: phase, message: "Stopped", staged: 1, finished: finished)
            return Situation(SetupReport(state: record, result: result, running: false, layout: intelLayout(), log: ""),
                             appleSilicon: false, started: .now)
        }
        XCTAssertEqual(situation(.staged), .waitingForRestart)
        XCTAssertEqual(situation(.staged, "success"), .unfinished(warning: "Look"))
        XCTAssertEqual(situation(.staged, "failed"), .failed("Why"))
        XCTAssertEqual(situation(.failed), .failed("Stopped"))
        XCTAssertEqual(situation(.installing), .interrupted)
        XCTAssertEqual(situation(.installed), .unfinished(warning: ""))
        XCTAssertEqual(situation(.installed, finished: true), .installed)
    }

    func testIntelDownloadIsVerified() async throws {
        let source = folder.appending(path: "image"), target = folder.appending(path: "copy")
        try Data("abc".utf8).write(to: source)
        try await Preparation.download(source, to: target)
        let digest = try await Preparation.digest(target)
        XCTAssertEqual(digest, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        do {
            try await Preparation.download(folder.appending(path: "missing"), to: target)
            XCTFail("A failed download was not noticed")
        } catch {}
    }

    func testMissingToolsBlock() {
        var bare = facts
        bare.hasTools = false
        let report = PreflightReport(facts: bare, inspection: nil, layout: nil, search: .missing(latest: "v1"))
        XCTAssertEqual(report.checks.first { $0.help == .installTools }?.passed, false)
        XCTAssertFalse(report.canInstall)
    }

    // MARK: Disk

    func testDiskBarKeepsEverySystem() async throws {
        let (_, setup, _) = try await fixture()
        let segments = setup.layout.segments(finnOS: 52_000_000_000)
        XCTAssertEqual(segments.map(\.name), ["Apple system", "macOS", "FinnOS", "macOS Beta", "BOOTCAMP", "Linux", "Apple system"])
        XCTAssertEqual(segments.map(\.size).reduce(0, +), setup.layout.partitions.map(\.size).reduce(0, +))
        XCTAssertEqual(setup.layout.others.map(\.name), ["macOS Beta", "BOOTCAMP", "Linux"])
    }

    // MARK: Situation

    func testSituations() {
        let now = Date(timeIntervalSince1970: 1000)
        func situation(_ phase: SetupRecord.Phase, staged: Double? = nil, running: Bool = false) -> Situation {
            Situation(record: SetupRecord(phase: phase, message: "Why", staged: staged, finished: nil), running: running, started: now)
        }
        XCTAssertEqual(Situation(record: nil, running: false, started: now), .notStarted)
        XCTAssertEqual(situation(.installing), .interrupted)
        XCTAssertEqual(situation(.installing, running: true), .running)
        XCTAssertEqual(situation(.staged, staged: 2000), .waitingForRestart)
        XCTAssertEqual(situation(.staged, staged: 500), .unconfirmed)
        XCTAssertEqual(situation(.installed), .installed)
        XCTAssertEqual(situation(.failed), .failed("Why"))
    }

    // MARK: Administrator command

    func testRootRunsOnlyUnchangedFiles() async throws {
        let (_, _, tools) = try await fixture()
        let zstd = tools.paths.zstd
        try FileManager.default.createDirectory(at: zstd.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data("zstd".utf8).write(to: zstd)
        let session = AdminSession(paths: tools.paths)
        // Same command, but without root: a private folder instead of root's, and layout instead of install.
        let command = try session.shellCommand("keep", .init())
            .replacingOccurrences(of: "/private/var/root/", with: folder.path + "/")
        let honest = try await Command.run("/bin/sh", ["-c", command])
        XCTAssertTrue(honest.errorText.contains("needs an administrator"), honest.errorText)
        try Data("print('changed')".utf8).write(to: tools.paths.engineFolder.appending(path: "finn_mac_setup.py"))
        let tampered = try await Command.run("/bin/sh", ["-c", command])
        XCTAssertNotEqual(tampered.status, 0)
        XCTAssertFalse(String(decoding: tampered.output, as: UTF8.self).contains("changed"))
        XCTAssertFalse(try FileManager.default.contentsOfDirectory(atPath: folder.path).contains { $0.hasPrefix("finnos-app") })
    }

    func testLayoutEntryMatchesTheSetupTool() throws {
        let partition = Partition(id: "disk0s2", uuid: "A", type: "Apple_APFS", offset: 7, size: 9, kind: .macos, name: "", active: true)
        XCTAssertEqual(String(decoding: try JSONEncoder().encode(AdminSession.LayoutEntry(partition)), as: UTF8.self), #"["A","Apple_APFS",7,9]"#)
    }

    func testOldEventsAreIgnored() throws {
        let file = folder.appending(path: "events.jsonl")
        try Data("{\"event\":\"password\"}\n".utf8).write(to: file)
        let follower = EventFollower(file: file)
        XCTAssertEqual(follower.read(), [])
        try FileManager.default.removeItem(at: file)
        try Data("{\"event\":\"step\",\"step\":1}\n{\"event\":\"comm".utf8).write(to: file)
        XCTAssertEqual(follower.read(), [.step(1)])
        let handle = try FileHandle(forWritingTo: file)
        try handle.seekToEnd()
        try handle.write(contentsOf: Data("itted\"}\n".utf8))
        XCTAssertEqual(follower.read(), [.committed])
    }

    func testPasswordPipe() async throws {
        let pipe = try PasswordPipe(folder: folder)
        do { try await pipe.send("x"); XCTFail("Nobody is reading") } catch {}
        let path = pipe.path
        let reader = Task { try await Command.run("/bin/cat", [path]).output }
        try await Task.sleep(for: .milliseconds(300))
        try await pipe.send("pass word")
        let answer = try await reader.value
        XCTAssertEqual(String(decoding: answer, as: UTF8.self), "pass word\n")
    }

    // MARK: Preparation

    func testDownloadFailureLeavesNothingBehind() async throws {
        let (_, _, tools) = try await fixture()
        try Data("import sys\nprint('{\"mode\": \"fetch-release\", \"ok\": false, \"error\": \"Checksum mismatch\"}')\nsys.exit(1)".utf8)
            .write(to: tools.paths.engineFolder.appending(path: "run_engine.py"))
        let target = folder.appending(path: "download")
        let files = MacRelease(tag: "v1", slug: "j713", rootfs: "a", rootfsSize: 1, bundle: "b", bundleSize: 1)
        do {
            _ = try await Preparation(tools: tools, folder: target).run(files, board: "j713") { _ in }
            XCTFail("Expected an error")
        } catch { XCTAssertEqual(error.localizedDescription, "Checksum mismatch") }
        XCTAssertFalse(FileManager.default.fileExists(atPath: target.path))
    }

    func testCancellingStopsTheDownload() async throws {
        let (_, _, tools) = try await fixture()
        let mark = folder.appending(path: "pid")
        try Data("import os, time\nopen('\(mark.path)', 'w').write(str(os.getpid()))\ntime.sleep(60)".utf8)
            .write(to: tools.paths.engineFolder.appending(path: "run_engine.py"))
        let target = folder.appending(path: "download")
        let task = Task {
            try await Preparation(tools: tools, folder: target).run(
                MacRelease(tag: "v1", slug: "j713", rootfs: "a", rootfsSize: 1, bundle: "b", bundleSize: 1), board: "j713") { _ in }
        }
        while (try? String(contentsOf: mark, encoding: .utf8))?.isEmpty != false { try await Task.sleep(for: .milliseconds(50)) }
        task.cancel()
        _ = await task.result
        XCTAssertNotEqual(kill(Int32(try String(contentsOf: mark, encoding: .utf8))!, 0), 0)
        XCTAssertFalse(FileManager.default.fileExists(atPath: target.path))
    }
}

private extension DiskLayout {
    init(_ other: DiskLayout, problems: [String], partitions: [Partition]) {
        self.init(disk: other.disk, name: other.name, size: other.size, free: other.free, shrinkable: other.shrinkable,
                  partitions: partitions, problems: problems, otherMacos: other.otherMacos)
    }
}
