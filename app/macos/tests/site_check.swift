// End-to-end check of SiteAPI against a throwaway server (tests/test_macos_app.py starts one):
// site_check <base-url> adds two entries in a row, the second after a stale revision was
// forced, and prints "ok". The caller then reads the tracking file.

import Foundation

@main
struct SiteCheck {
    static func main() async {
        guard CommandLine.arguments.count == 2, let base = URL(string: CommandLine.arguments[1]) else {
            print("usage: site_check <base-url>"); exit(2)
        }
        let api = SiteAPI(base: base)
        do {
            try await api.add(QuickEntry(title: "First", url: "https://x.edu/a",
                                         due: Day(iso: "2027-01-31"), note: "n1"))
            try await api.add(QuickEntry(title: "Second", url: "", due: nil, note: ""))
            let (data, _) = try await api.state()
            print(data.map { String(decoding: $0, as: UTF8.self) } ?? "none")
            print("told \(await api.tell(.denied))")
            switch await api.announcements() {
            case .success(let said): print("announced \(said.own.map(\.title))")
            case .failure(let why): print("silent: \(why)")
            }
            var nobody = SiteAPI(base: URL(string: "http://127.0.0.1:9/")!)
            if case .failure(let why) = await nobody.announcements() { print("nobody: \(why)") }
            nobody = SiteAPI(base: base.appendingPathComponent("theme.js/"))
            if case .failure(let why) = await nobody.announcements() { print("another server: \(why)") }
            print("ok")
        } catch {
            print("error: \(error.localizedDescription)"); exit(1)
        }
    }
}
