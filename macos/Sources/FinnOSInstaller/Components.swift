import SwiftUI

/// A grouped form with a bar for the buttons, the layout every page shares.
struct PageLayout<Content: View, Footer: View>: View {
    @ViewBuilder let content: Content
    @ViewBuilder let footer: Footer

    var body: some View {
        Form { content }
            .formStyle(.grouped)
            .safeAreaInset(edge: .bottom, spacing: 0) {
                VStack(spacing: 0) {
                    Divider()
                    HStack(spacing: 12) { footer }
                        .controlSize(.large)
                        .padding(.horizontal, 20)
                        .padding(.vertical, 14)
                }
                .background(.bar)
            }
    }
}

/// The page title above the first card. Form rows always get a card, section headers do not.
struct TitledSection<Heading: View, Rows: View>: View {
    var name: String?
    @ViewBuilder let rows: Rows
    @ViewBuilder let heading: Heading

    var body: some View {
        Section {
            rows
        } header: {
            VStack(alignment: .leading, spacing: 24) {
                heading.font(.body).foregroundStyle(.primary)
                if let name { Text(name).font(.headline).foregroundStyle(.primary) }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.bottom, name == nil ? 8 : 0)
        }
    }
}

struct PageHeading: View {
    let title: String
    let detail: String

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
            Text(detail).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// A row with something at its trailing edge, centered like the rows in System Settings.
struct Row<Trailing: View>: View {
    let title: String
    var detail: String?
    let symbol: String
    @ViewBuilder let trailing: Trailing

    var body: some View {
        HStack(spacing: 12) {
            RowLabel(title: title, detail: detail, symbol: symbol)
            Spacer(minLength: 12)
            trailing
        }
        .accessibilityElement(children: .contain)
    }
}

struct RowLabel: View {
    let title: String
    var detail: String?
    let symbol: String

    var body: some View {
        Label {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                if let detail {
                    Text(detail).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }
        } icon: {
            Image(systemName: symbol).imageScale(.large).foregroundStyle(.primary)
        }
        .labelStyle(CenteredLabel())
    }
}

private struct CenteredLabel: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 12) {
            configuration.icon.frame(width: 24)
            configuration.title
        }
    }
}

struct Notice: View {
    enum Kind { case working, ready, attention, failed }

    let kind: Kind
    let title: String
    var message = ""

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Group {
                switch kind {
                case .working: ProgressView().controlSize(.small)
                case .ready: Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                case .attention: Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                case .failed: Image(systemName: "xmark.octagon.fill").foregroundStyle(.red)
                }
            }
            .frame(width: 24)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).fontWeight(.semibold)
                if !message.isEmpty {
                    Text(message).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        .textSelection(.enabled)
                }
            }
        }
        .accessibilityElement(children: .combine)
    }
}

struct PasswordSheet: View {
    @EnvironmentObject private var model: AppModel
    @State private var password = ""

    var body: some View {
        Form {
            Section {
                SecureField("Password", text: $password).onSubmit(send)
            } header: {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Enter the password for \(NSFullUserName())").font(.headline)
                    Text("macOS needs it to change the startup disk. FinnOS Installer passes it on and does not save it.")
                        .foregroundStyle(.secondary).font(.body)
                }
            }
        }
        .formStyle(.grouped)
        .frame(width: 420, height: 190)
        .interactiveDismissDisabled()
        .toolbar {
            ToolbarItem(placement: .cancellationAction) { Button("Cancel") { model.answer(password: "") } }
            ToolbarItem(placement: .confirmationAction) { Button("Continue", action: send).disabled(password.isEmpty) }
        }
    }

    private func send() {
        guard !password.isEmpty else { return }
        model.answer(password: password)
        password = ""
    }
}

/// One numbered instruction for something the app cannot do itself.
struct Step: View {
    let number: Int
    let text: String
    var command: String?

    init(_ number: Int, _ text: String, command: String? = nil) { (self.number, self.text, self.command) = (number, text, command) }

    var body: some View {
        Label {
            VStack(alignment: .leading, spacing: 4) {
                Text(text)
                if let command { Text(command).font(.body.monospaced()).textSelection(.enabled) }
            }
        } icon: {
            Image(systemName: "\(number).circle").imageScale(.large)
        }
    }
}
