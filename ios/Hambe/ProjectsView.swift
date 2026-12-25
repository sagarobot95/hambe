import SwiftUI

struct ProjectsView: View {
    @Environment(Store.self) private var store
    @Environment(\.scenePhase) private var phase
    @State private var path: [ThreadRef] = []
    @State private var creating = false
    @State private var settings = false
    @AppStorage("chats") private var chats = false
    private var chatSpace: Project? { store.projects.first(where: \.isChat) }

    var body: some View {
        NavigationStack(path: $path) {
            List {
                if !store.problem.isEmpty { Label(store.problem, systemImage: "wifi.exclamationmark").foregroundStyle(.red).listRowBackground(Theme.card) }
                if chatSpace != nil {
                    Picker("Show", selection: $chats) { Text("Chats").tag(true); Text("Projects").tag(false) }
                        .pickerStyle(.segmented).listRowBackground(Color.clear).listRowInsets(EdgeInsets()).listRowSeparator(.hidden)
                }
                ForEach(store.projects.filter { $0.isChat == (chats && chatSpace != nil) }) { p in
                    Section {
                        if p.threads.isEmpty { Text(p.isChat ? "Ask about anything on the web, or plan something" : "No threads yet").foregroundStyle(.secondary).listRowBackground(Theme.card) }
                        ForEach(p.threads) { t in
                            let ref = ThreadRef(workspace: p.id, id: t.id)
                            NavigationLink(value: ref) { Row(thread: t) }
                                .listRowBackground(Theme.card)
                                .swipeActions {
                                    Button("Archive") { Task { do { try await store.api?.archive(ref) } catch { store.problem = Store.explain(error) } } }.tint(Theme.rust)
                                }
                        }
                    } header: { Label(p.isChat ? "Web and planning" : p.name, systemImage: p.isChat ? "globe" : "folder.fill").foregroundStyle(Theme.accent).textCase(nil).font(.headline) }
                }
            }
            .overlay { if !store.loaded && store.problem.isEmpty { ProgressView() } }
            .scrollContentBackground(.hidden)
            .background(Theme.background)
            .navigationTitle("Hambe")
            .navigationDestination(for: ThreadRef.self) { ThreadView(ref: $0) }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { Button { settings = true } label: { HambeIcon(size: 32) }.accessibilityLabel("Settings") }
                ToolbarItem(placement: .topBarTrailing) {
                    Button { creating = true } label: { Image(systemName: "square.and.pencil") }.accessibilityLabel(chats && chatSpace != nil ? "New chat" : "New thread").disabled(store.projects.isEmpty)
                }
            }
            .sheet(isPresented: $creating) { NewThreadView(chat: chats ? chatSpace : nil) { path = [$0] } }
            .confirmationDialog("Connected to \(store.address)", isPresented: $settings, titleVisibility: .visible) {
                Button("Unpair this phone", role: .destructive) { store.unpair() }
            }
            // The thread view does its own following; a phone in the pocket does none.
            .task(id: phase == .active && path.isEmpty) { if phase == .active && path.isEmpty { await store.follow() } }
        }
    }
}

private struct Row: View {
    let thread: ThreadRow
    var body: some View {
        HStack(spacing: 12) {
            Group {
                if thread.question { Image(systemName: "questionmark.circle.fill").foregroundStyle(Theme.accent) }
                else if thread.status == "running" { ProgressView() }
                else if thread.status == "failed" { Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.red) }
                else { Circle().fill(thread.unseen ? Theme.accent : .clear).frame(width: 9, height: 9) }
            }
            .frame(width: 24)
            VStack(alignment: .leading, spacing: 2) {
                Text(thread.title).font(.body.weight(thread.unseen ? .semibold : .regular)).lineLimit(1)
                Text(thread.question ? "Hambe has a question for you" : thread.preview).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
            }
        }
    }
}

struct NewThreadView: View {
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    let chat: Project?
    let opened: (ThreadRef) -> Void
    @State private var project = ""
    @State private var text = ""
    @State private var worktree = false
    @State private var busy = false
    @State private var problem = ""
    @FocusState private var typing: Bool

    var body: some View {
        NavigationStack {
            VStack(spacing: 16) {
                HambeIcon(size: 72)
                if chat == nil {
                    Picker("Project", selection: $project) { ForEach(store.projects.filter { !$0.isChat }) { Text($0.name).tag($0.id) } }.pickerStyle(.menu)
                }
                TextField(chat == nil ? "What should Hambe do?" : "Search the web or plan something", text: $text, axis: .vertical).lineLimit(4...10).focused($typing).accessibilityIdentifier("prompt")
                    .padding(14).background(Theme.card, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                if chat == nil { Toggle("Separate copy (git worktree)", isOn: $worktree).tint(Theme.rust) }
                if !problem.isEmpty { Text(problem).foregroundStyle(.red) }
                Button(busy ? "Starting…" : "Start") {
                    busy = true
                    Task {
                        do {
                            guard let ref = try await store.api?.create(workspace: project, text: text, worktree: worktree) else { return }
                            dismiss()
                            opened(ref)
                        } catch { problem = Store.explain(error) }
                        busy = false
                    }
                }
                .buttonStyle(YellowButton()).disabled(busy || project.isEmpty || text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                Spacer()
            }
            .padding(20).background(Theme.background)
            .navigationTitle(chat == nil ? "New thread" : "New chat").navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
            .onAppear { project = (chat ?? store.projects.first { !$0.isChat })?.id ?? ""; typing = true }
        }
    }
}
