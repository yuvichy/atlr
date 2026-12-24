// What the app would say over time, with nothing shown: simulate FILE, where FILE holds
// [{"now": "2027-01-04T09:05:00-06:00", "said": <an answer of GET /api/reminders>}, …], in order of time.
// A row may also say {"mac": "on" | "asleep" | "off"}, {"app": false} (atlr is not running), {"saved": true}
// (the page saved a mark) and {"cleared": true} (Notification Center was emptied). Without "said" the
// server does not answer. macOS is played here: it says what it was given when the time comes, late
// after sleep, and never what it missed while the Mac was off. Prints "when | title | subtitle | body".

import Foundation

@main
struct Simulate {
    @MainActor static func main() async {
        guard CommandLine.arguments.count == 2,
              let data = FileManager.default.contents(atPath: CommandLine.arguments[1]),
              let rows = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]]
        else { print("usage: simulate FILE"); exit(2) }
        var log = NoticeLog(url: nil), pending: [String: Notice] = [:], held: [Notice] = []
        var delivered: Set<String> = [], checkedAt = Date.distantPast, lastLook: Date?, heard = Heard()
        let clock = ISO8601DateFormatter()
        clock.timeZone = .current
        func say(_ n: Notice, _ when: Date) {
            print("\(clock.string(from: when)) | \(n.title) | \(n.subtitle) | \(n.body)")
            delivered.insert(n.key)
        }
        var mac = "on", tries = 0
        for row in rows {
            let now = instant(row["now"] as! String)!
            for n in pending.values.sorted(by: { ($0.at, $0.key) < ($1.at, $1.key) }) where n.at <= now {
                pending[n.key] = nil
                if mac == "on" { say(n, n.at) } else if mac == "asleep" { held.append(n) }
            }
            let was = mac
            mac = row["mac"] as? String ?? "on"
            if mac == "off" { held = [] }
            if mac != "on" { continue }
            held.forEach { say($0, now) }
            held = []
            if row["cleared"] as? Bool == true { delivered = [] }
            if row["app"] as? Bool == false || was == "off" { lastLook = nil; heard = Heard() }
            if row["app"] as? Bool == false { continue }
            guard lastLook == nil || row["saved"] as? Bool == true || shouldAsk(log, checkedAt: checkedAt, now: now)
            else { lastLook = now; continue }
            checkedAt = now
            log = reckoned(log, pending: Set(pending.keys), delivered: delivered, lastLook: lastLook,
                           now: now, today: Day(now))
            lastLook = now
            guard let raw = row["said"], let said = parseAnnouncements(try! JSONSerialization.data(withJSONObject: raw))
            else {
                if log.silentSince == nil { log.silentSince = now }
                for n in overdue(log, now: now) {
                    say(n, now)
                    let done = Set(n.settles)
                    log.planned = log.planned.filter { done.isDisjoint(with: $0.value.notice.settles) }
                    log.add(done, today: Day(now))
                }
                tries += 1
                if let n = silenceNotice(log, .down, tries: tries, now: now) { say(n, now); log.silenceSaid = true }
                continue
            }
            tries = 0
            log.silentSince = nil
            log.silenceSaid = false
            log = await carryOut(
                plan(said.own, log: log, pending: Set(pending.keys), news: heard.news(said.own, now: now), now: now),
                log: log, today: Day(now),
                post: { say($0, now); return true },
                schedule: { pending[$0.key] = $0; return true },
                cancel: { $0.forEach { pending[$0] = nil } })
            if let step = summary(said, log: log, now: now) {
                if let notice = step.notice {
                    say(notice, now)
                    log.summarised.formUnion(said.closing.map(\.key))
                }
                log.summaryDay = step.day
            }
        }
    }
}
