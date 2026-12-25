import SwiftUI

struct ThreadView: View {
    @Environment(Store.self) private var store
    @Environment(\.scenePhase) private var phase
    let ref: ThreadRef
    @State private var thread: ThreadDetail?
    @State private var text = ""
    @State private var problem = ""
    @State private var answered = ""

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 14) {
                ForEach(thread?.items ?? []) { ItemView(item: $0) }
                if thread?.running == true && question == nil { Label("Working…", systemImage: "circle.dotted").foregroundStyle(.secondary).symbolEffect(.pulse) }
                if let e = thread?.error, !e.isEmpty { Text(e).foregroundStyle(.red) }
                if !problem.isEmpty { Text(problem).foregroundStyle(.red) }
            }
            .padding(16)
        }
        .defaultScrollAnchor(.bottom)
        .scrollDismissesKeyboard(.interactively)
        .overlay { if thread == nil && problem.isEmpty { ProgressView() } }
        .background(Theme.background)
        .safeAreaInset(edge: .bottom) {
            VStack(spacing: 10) {
                if let q = question { QuestionCard(question: q) { v in answered = q.requestId; act { try await $0.answer(ref, q, v) } failed: { answered = "" } } }
                composer
            }
            .padding(12).background(.bar)
        }
        .navigationTitle(thread?.title ?? "").navigationBarTitleDisplayMode(.inline)
        .task(id: phase == .active) { if phase == .active { await follow() } }
    }

    private var question: Question? { thread?.question.flatMap { $0.requestId == answered ? nil : $0 } }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let n = thread?.note, !n.isEmpty { Text(n).font(.caption).foregroundStyle(.secondary) }
            HStack(alignment: .bottom, spacing: 10) {
                TextField("Message Hambe", text: $text, axis: .vertical).lineLimit(1...6).padding(.horizontal, 14).padding(.vertical, 10)
                    .background(Theme.card, in: RoundedRectangle(cornerRadius: 20, style: .continuous)).accessibilityIdentifier("message")
                if thread?.running == true && text.isEmpty {
                    round("stop.fill", "Stop") { act { try await $0.stop(ref) } }
                } else {
                    round("arrow.up", "Send") {
                        let t = text
                        text = ""
                        act { try await $0.send(ref, t) } failed: { text = t }
                    }
                    .disabled(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
        }
    }

    private func round(_ symbol: String, _ label: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol).font(.headline).foregroundStyle(Theme.black).frame(width: 40, height: 40).background(Theme.gradient, in: Circle())
        }
        .accessibilityLabel(label)
    }

    private func act(_ what: @escaping (API) async throws -> Void, failed: @escaping () -> Void = {}) {
        guard let api = store.api else { return }
        problem = ""
        Task { do { try await what(api) } catch { problem = Store.explain(error); failed() } }
    }

    private func follow() async {
        while !Task.isCancelled, let api = store.api {
            do {
                let t = try await api.thread(ref)
                if thread == nil { problem = "" }
                thread = t
                try await api.wait(since: t.rev)
            } catch {
                if Task.isCancelled { return }
                problem = Store.explain(error)
                try? await Task.sleep(for: .seconds(3))
                if !Task.isCancelled { thread = thread; problem = "" }
            }
        }
    }
}

private struct ItemView: View {
    let item: Item
    @State private var open = false

    var body: some View {
        switch item.kind {
        case "user":
            Text(item.text).textSelection(.enabled).foregroundStyle(Theme.black).padding(.horizontal, 14).padding(.vertical, 10)
                .background(Theme.gradient, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
                .frame(maxWidth: .infinity, alignment: .trailing).padding(.leading, 48)
        case "hambe":
            HStack(alignment: .top, spacing: 10) {
                HambeIcon(size: 28)
                Rich(text: item.text).frame(maxWidth: .infinity, alignment: .leading)
            }
        case "tool":
            VStack(alignment: .leading, spacing: 6) {
                Button { open.toggle() } label: {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Image(systemName: item.status == "error" ? "xmark.circle" : item.status == "running" ? "circle.dotted" : "checkmark.circle")
                            .foregroundStyle(item.status == "error" ? .red : Theme.accent)
                        Text(item.text).font(.footnote.monospaced()).lineLimit(open ? nil : 2).multilineTextAlignment(.leading)
                    }
                }
                .buttonStyle(.plain)
                if open && !item.detail.isEmpty { Text(item.detail).font(.caption.monospaced()).foregroundStyle(.secondary).textSelection(.enabled) }
            }
            .padding(10).frame(maxWidth: .infinity, alignment: .leading).background(Theme.card, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        default:
            Text(item.text).font(.caption).foregroundStyle(.secondary).frame(maxWidth: .infinity)
        }
    }
}

/// Markdown text with code blocks.
private struct Rich: View {
    let text: String
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Array(text.components(separatedBy: "```").enumerated()), id: \.offset) { i, part in
                if i % 2 == 1 {
                    ScrollView(.horizontal) {
                        Text(part.split(separator: "\n", maxSplits: 1, omittingEmptySubsequences: false).last.map(String.init)?.trimmingCharacters(in: .newlines) ?? "")
                            .font(.footnote.monospaced()).padding(10)
                    }
                    .background(Theme.card, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                } else if !part.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    Text((try? AttributedString(markdown: part.trimmingCharacters(in: .whitespacesAndNewlines),
                                                options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(part))
                }
            }
        }
        .textSelection(.enabled)
    }
}

private struct QuestionCard: View {
    let question: Question
    let answer: (String?) -> Void
    @State private var text = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 10) {
                HambeIcon(size: 32)
                ScrollView { Text(question.title + (question.message.isEmpty ? "" : "\n\(question.message)")).font(.callout.weight(.semibold)).frame(maxWidth: .infinity, alignment: .leading) }
                    .frame(maxHeight: 140).fixedSize(horizontal: false, vertical: true)
            }
            switch question.kind {
            case "select": ForEach(question.options, id: \.self) { o in choice(o) { answer(o) } }
            case "confirm": choice("Yes") { answer("Yes") }; choice("No") { answer("No") }
            default:
                TextField("Your answer", text: $text, axis: .vertical).padding(10).background(Theme.background, in: RoundedRectangle(cornerRadius: 10))
                choice("Send answer") { answer(text) }
            }
            Button("Cancel", role: .cancel) { answer(nil) }.frame(maxWidth: .infinity)
        }
        .padding(14).background(Theme.card, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).stroke(Theme.orange, lineWidth: 1.5))
        .onAppear { text = question.initial }
    }

    private func choice(_ label: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) { Text(label).frame(maxWidth: .infinity).padding(.vertical, 10) }
            .foregroundStyle(Theme.black).background(Theme.gradient, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}
