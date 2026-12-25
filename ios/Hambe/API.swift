import Foundation
import Security

struct Project: Decodable, Identifiable, Hashable {
    let id: String, name: String
    let chat: Bool?
    let threads: [ThreadRow]
    var isChat: Bool { chat == true }
}

struct ThreadRow: Decodable, Identifiable, Hashable {
    let id: String, title: String, status: String, updatedAt: String, preview: String
    let unseen: Bool, question: Bool
}

struct Item: Decodable, Identifiable, Hashable {
    let id: String, kind: String, text: String, detail: String, status: String
}

struct Question: Decodable, Hashable {
    let requestId: String, kind: String, title: String, message: String
    let options: [String]
    let initial: String
}

struct ThreadDetail: Decodable {
    let rev: Int
    let id: String, workspace: String, title: String, status: String, note: String, error: String
    let question: Question?
    let items: [Item]
    var running: Bool { status == "running" }
}

struct ThreadRef: Hashable, Codable { let workspace: String, id: String }

struct HambeError: LocalizedError {
    let status: Int, text: String
    var errorDescription: String? { text }
}

/// Talks to pi/phone/gateway.js on the laptop, through Tailscale.
struct API {
    let base: URL
    let token: String?

    /// "hambe.something.ts.net" or a full address. Unencrypted addresses are only for tests on this device.
    static func url(_ text: String) -> URL? {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard let u = URL(string: t.contains("://") ? t : "https://\(t)"), let host = u.host(), !host.isEmpty else { return nil }
        return u.scheme == "https" || (u.scheme == "http" && host == "localhost") ? u : nil
    }

    private static let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 45
        c.waitsForConnectivity = false
        return URLSession(configuration: c)
    }()

    private struct Empty: Decodable {}
    private struct Failure: Decodable { let error: String }

    private func call<T: Decodable>(_ method: String, _ path: String, query: [String: String] = [:], body: [String: Any]? = nil) async throws -> T {
        var parts = URLComponents(url: base.appending(path: path), resolvingAgainstBaseURL: false)!
        if !query.isEmpty { parts.queryItems = query.map { URLQueryItem(name: $0.key, value: $0.value) } }
        // A plus sign would arrive as a space.
        parts.percentEncodedQuery = parts.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        var r = URLRequest(url: parts.url!)
        r.httpMethod = method
        if let token { r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        if let body {
            r.httpBody = try JSONSerialization.data(withJSONObject: body)
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let (data, response) = try await Self.session.data(for: r)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard status == 200 else {
            let said = (try? JSONDecoder().decode(Failure.self, from: data))?.error
            throw HambeError(status: status, text: said ?? "Hambe isn't running on the laptop (\(status)).")
        }
        return try JSONDecoder().decode(T.self, from: data)
    }

    func pair(code: String, name: String) async throws -> String {
        struct R: Decodable { let token: String }
        let r: R = try await call("POST", "v1/pair", body: ["code": code, "name": name])
        return r.token
    }
    func projects() async throws -> (Int, [Project]) {
        struct R: Decodable { let rev: Int; let projects: [Project] }
        let r: R = try await call("GET", "v1/projects")
        return (r.rev, r.projects)
    }
    func thread(_ t: ThreadRef) async throws -> ThreadDetail {
        try await call("GET", "v1/thread", query: ["workspace": t.workspace, "id": t.id])
    }
    /// Returns when something changed on the laptop, or after 25 seconds.
    func wait(since rev: Int) async throws {
        struct R: Decodable { let rev: Int }
        let _: R = try await call("GET", "v1/wait", query: ["since": String(rev)])
    }
    func create(workspace: String, text: String, worktree: Bool) async throws -> ThreadRef {
        try await call("POST", "v1/threads", body: ["workspace": workspace, "text": text, "worktree": worktree])
    }
    func send(_ t: ThreadRef, _ text: String) async throws { try await act("send", t, ["text": text]) }
    func stop(_ t: ThreadRef) async throws { try await act("stop", t) }
    func archive(_ t: ThreadRef) async throws { try await act("archive", t) }
    func answer(_ t: ThreadRef, _ q: Question, _ value: String?) async throws {
        try await act("answer", t, ["requestId": q.requestId, "value": value ?? NSNull()])
    }
    private func act(_ what: String, _ t: ThreadRef, _ more: [String: Any] = [:]) async throws {
        let _: Empty = try await call("POST", "v1/\(what)", body: more.merging(["workspace": t.workspace, "id": t.id]) { a, _ in a })
    }
}

/// The laptop's address and this phone's key, in the iPhone's keychain, never in backups.
enum Keychain {
    private static let query: [CFString: Any] = [kSecClass: kSecClassGenericPassword, kSecAttrService: "hambe", kSecAttrAccount: "laptop"]
    struct Saved: Codable { let address: String, token: String }

    static func load() -> Saved? {
        var out: CFTypeRef?
        let q = query.merging([kSecReturnData: true]) { a, _ in a }
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        return try? JSONDecoder().decode(Saved.self, from: d)
    }
    static func save(_ s: Saved?) {
        SecItemDelete(query as CFDictionary)
        guard let s, let d = try? JSONEncoder().encode(s) else { return }
        SecItemAdd(query.merging([kSecValueData: d, kSecAttrAccessible: kSecAttrAccessibleWhenUnlockedThisDeviceOnly]) { a, _ in a } as CFDictionary, nil)
    }
}
