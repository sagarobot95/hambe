import SwiftUI

struct ProjectsView: View {
    @Environment(Store.self) private var store
    @Environment(\.scenePhase) private var phase
    @State private var path: [ThreadRef] = []
    @State private var creating = false
    @State private var settings = false

    var body: some View {
        NavigationStack(path: $path) {
            List {
                if !store.problem.isEmpty { Label(store.problem, systemImage: "wifi.exclamationmark").foregroundStyle(.red).listRowBackground(Theme.card) }
                ForEach(store.projects) { p in
                    Section {
                        if p.threads.isEmpty { Text("No threads yet").foregroundStyle(.secondary).listRowBackground(Theme.card) }
                        ForEach(p.threads) { t in
                            let ref = ThreadRef(workspace: p.id, id: t.id)
                            NavigationLink(value: ref) { Row(thread: t) }
                                .listRowBackground(Theme.card)
                                .swipeActions {
                                    Button("Archive") { Task { do { try await store.api?.archive(ref) } catch { store.problem = Store.explain(error) } } }.tint(Theme.orange)
                                }
                        }
                    } header: { Label(p.name, systemImage: "folder.fill").foregroundStyle(Theme.accent).textCase(nil).font(.headline) }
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
                    Button { creating = true } label: { Image(systemName: "square.and.pencil") }.accessibilityLabel("New thread").disabled(store.projects.isEmpty)
                }
            }
            .sheet(isPresented: $creating) { NewThreadView { path = [$0] } }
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
                if thread.question { Image(systemName: "questionmark.circle.fill").foregroundStyle(Theme.orange) }
                else if thread.status == "running" { ProgressView() }
                else if thread.status == "failed" { Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.red) }
                else { Circle().fill(thread.unseen ? Theme.orange : .clear).frame(width: 9, height: 9) }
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
                Picker("Project", selection: $project) { ForEach(store.projects) { Text($0.name).tag($0.id) } }.pickerStyle(.menu)
                TextField("What should Hambe do?", text: $text, axis: .vertical).lineLimit(4...10).focused($typing).accessibilityIdentifier("prompt")
                    .padding(14).background(Theme.card, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                Toggle("Work on a separate copy (git worktree)", isOn: $worktree).tint(Theme.orange)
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
                .buttonStyle(OrangeButton()).disabled(busy || project.isEmpty || text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                Spacer()
            }
            .padding(20).background(Theme.background)
            .navigationTitle("New thread").navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
            .onAppear { project = store.projects.first?.id ?? ""; typing = true }
        }
    }
}
