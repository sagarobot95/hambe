import SwiftUI

@MainActor @Observable
final class Store {
    private(set) var api: API?
    private(set) var address = ""
    var projects: [Project] = []
    var problem = ""
    var loaded = false

    init() {
        #if DEBUG
        // The UI test talks to ios/tools/mock.py.
        let env = ProcessInfo.processInfo.environment
        if let a = env["HAMBE_ADDRESS"], let u = API.url(a) {
            address = a
            if let t = env["HAMBE_TOKEN"] { api = API(base: u, token: t) }
            return
        }
        #endif
        if let s = Keychain.load(), let u = API.url(s.address) {
            address = s.address
            api = API(base: u, token: s.token)
        }
    }

    func pair(address: String, code: String) async throws {
        guard let u = API.url(address) else { throw HambeError(status: 0, text: "That address doesn't look right.") }
        let token = try await API(base: u, token: nil).pair(code: code, name: UIDevice.current.name)
        Keychain.save(.init(address: address, token: token))
        self.address = address
        api = API(base: u, token: token)
    }

    func unpair() {
        Keychain.save(nil)
        api = nil
        projects = []
        loaded = false
    }

    /// Keeps the list fresh until the view goes away.
    func follow() async {
        while !Task.isCancelled, let api {
            do {
                let (rev, p) = try await api.projects()
                projects = p
                loaded = true
                problem = ""
                try await api.wait(since: rev)
            } catch {
                if Task.isCancelled { return }
                problem = Self.explain(error)
                try? await Task.sleep(for: .seconds(3))
            }
        }
    }

    static func explain(_ e: Error) -> String {
        if let h = e as? HambeError { return h.status == 401 ? "This phone is no longer paired. Unpair it in Settings, then pair again." : h.text }
        if e is URLError { return "Can't reach the laptop. Is it on, is Hambe running there, and is Tailscale on?" }
        return e.localizedDescription
    }
}
