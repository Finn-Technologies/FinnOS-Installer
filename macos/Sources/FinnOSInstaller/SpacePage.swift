import Charts
import InstallerCore
import SwiftUI

struct SpacePage: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        if let report = model.report, let layout = report.layout, let limits = report.limits, let macOS = layout.macOS {
            let chosen = SpaceLimits.bytes(model.size)
            PageLayout {
                TitledSection(name: "Disk") {
                    RowLabel(title: layout.name ?? "Internal drive", detail: Format.size(layout.size ?? 0),
                             symbol: "internaldrive")
                    DiskChart(segments: layout.segments(finnOS: chosen))
                } heading: {
                    PageHeading(title: "Choose space for FinnOS", detail: "The space comes from free space on the macOS drive.")
                }
                Section("Size") {
                    Row(title: "Space for FinnOS (GB)", detail: "From \(limits.minimum) GB to \(limits.maximum) GB",
                        symbol: "arrow.up.left.and.arrow.down.right") {
                        // A slider needs a range. With one possible size there is nothing to choose.
                        if limits.minimum < limits.maximum {
                            Slider(value: Binding { Double(model.size) } set: { model.size = Int($0.rounded()) },
                                   in: Double(limits.minimum)...Double(limits.maximum))
                                .frame(width: 180)
                                .labelsHidden()
                                .accessibilityLabel("Space for FinnOS in gigabytes")
                        }
                        TextField("", value: size(limits), format: .number)
                            .labelsHidden().multilineTextAlignment(.trailing).frame(width: 56)
                            .textFieldStyle(.roundedBorder)
                            .accessibilityLabel("Exact space for FinnOS in gigabytes")
                        Stepper("", value: size(limits), in: limits.minimum...limits.maximum).labelsHidden()
                            .accessibilityLabel("Space for FinnOS")
                    }
                    Row(title: "macOS keeps", detail: "\(Format.size((layout.free ?? 0) - chosen)) of it stays free.\(model.isIntel ? " Setup also borrows 3 GB until FinnOS is installed." : "")",
                        symbol: "macwindow") {
                        Text(Format.size(macOS.size - chosen)).foregroundStyle(.secondary)
                    }
                }
                if !layout.others.isEmpty || !layout.otherMacos.isEmpty {
                    Section {
                        ForEach(layout.otherMacos, id: \.self) { name in
                            Row(title: name, detail: "Another macOS", symbol: "macwindow") {
                                Text("Shares the macOS space").foregroundStyle(.secondary)
                            }
                        }
                        ForEach(layout.others) { partition in
                            Row(title: partition.name, detail: partition.kindName, symbol: partition.symbol) {
                                Text(Format.size(partition.size)).foregroundStyle(.secondary)
                            }
                        }
                    } header: {
                        Text("Also on this disk")
                    } footer: {
                        Text("Setup does not change these.")
                    }
                }
            } footer: {
                Spacer()
                Button("Next", action: model.showReview)
                    .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
            }
        }
    }

    private func size(_ limits: SpaceLimits) -> Binding<Int> {
        Binding { model.size } set: { model.size = min(limits.maximum, max(limits.minimum, $0)) }
    }
}

/// How the disk is shared, in disk order.
struct DiskChart: View {
    let segments: [DiskSegment]

    var body: some View {
        Chart(segments) { segment in
            BarMark(x: .value("Size", segment.size), y: .value("Disk", ""), height: .fixed(56))
                .foregroundStyle(by: .value("Partition", segment.name))
                .annotation(position: .overlay, alignment: .leading) {
                    if Double(segment.size) > total * 0.16 {
                        VStack(alignment: .leading, spacing: 1) {
                            Text(segment.name).fontWeight(.semibold)
                            Text(Format.size(segment.size)).font(.caption)
                        }
                        .lineLimit(1)
                        .foregroundStyle(segment.kind == .chosen ? Color.white : .primary)
                        .padding(.leading, 10)
                    }
                }
                .accessibilityLabel(segment.name)
                .accessibilityValue(Format.size(segment.size))
        }
        .chartForegroundStyleScale(domain: names, range: names.map(color))
        .chartXAxis(.hidden)
        .chartYAxis(.hidden)
        .chartXScale(domain: 0...total)
        .chartPlotStyle { $0.frame(height: 56).clipShape(RoundedRectangle(cornerRadius: 6)) }
        .chartLegend(position: .bottom, alignment: .leading, spacing: 10)
        .padding(.vertical, 4)
    }

    private var total: Double { max(1, Double(segments.map(\.size).reduce(0, +))) }

    private var names: [String] {
        segments.map(\.name).reduce(into: []) { if !$0.contains($1) { $0.append($1) } }
    }

    private func color(_ name: String) -> Color {
        switch segments.first(where: { $0.name == name })?.kind {
        case .chosen: .accentColor
        case .running: Color(nsColor: .systemGray).opacity(0.35)
        case .partition(.macos): Color(nsColor: .systemIndigo).opacity(0.5)
        case .partition(.windows): Color(nsColor: .systemTeal).opacity(0.6)
        case .partition(.linux): Color(nsColor: .systemOrange).opacity(0.6)
        case .partition(.data): Color(nsColor: .systemMint).opacity(0.6)
        case .free: Color(nsColor: .systemGray).opacity(0.12)
        default: Color(nsColor: .systemGray).opacity(0.75)
        }
    }
}
