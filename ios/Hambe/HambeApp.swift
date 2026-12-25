import SwiftUI

@main
struct HambeApp: App {
    @State private var store = Store()
    /// The UI test takes a picture of the dark colours.
    private var dark: Bool {
        #if DEBUG
        return ProcessInfo.processInfo.environment["HAMBE_DARK"] != nil
        #else
        return false
        #endif
    }
    var body: some Scene {
        WindowGroup {
            Group { if store.api == nil { PairView() } else { ProjectsView() } }
                .environment(store)
                .tint(Theme.accent)
                .preferredColorScheme(dark ? .dark : nil)
        }
    }
}

struct PairView: View {
    @Environment(Store.self) private var store
    @State private var address = ""
    @State private var code = ""
    @State private var problem = ""
    @State private var busy = false

    var body: some View {
        ScrollView {
            VStack(spacing: 18) {
                HambeIcon(size: 120).padding(.top, 48)
                Text("Hambe").font(.largeTitle.bold())
                Text("On the laptop, run **hambe --pair**. It shows an address and a code.")
                    .multilineTextAlignment(.center).foregroundStyle(.secondary)
                TextField("Address, like hambe.name.ts.net", text: $address).keyboardType(.URL).accessibilityIdentifier("address").field()
                TextField("Code, like ABCD-EFGH", text: $code).textInputAutocapitalization(.characters).accessibilityIdentifier("code").field()
                if !problem.isEmpty { Text(problem).foregroundStyle(.red).multilineTextAlignment(.center) }
                Button(busy ? "Pairing…" : "Pair this phone") {
                    busy = true
                    Task {
                        do { try await store.pair(address: address, code: code) } catch { problem = Store.explain(error) }
                        busy = false
                    }
                }
                .buttonStyle(YellowButton()).disabled(busy || address.isEmpty || code.isEmpty)
            }
            .padding(24).frame(maxWidth: 480).frame(maxWidth: .infinity)
        }
        .background(Theme.background)
        .onAppear { address = store.address }
    }
}

private extension View {
    func field() -> some View {
        autocorrectionDisabled().textInputAutocapitalization(.never).padding(14)
            .background(Theme.card, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    }
}
