// Tests for Logic.swift, run by app/macos/test.sh (and tests/test_macos_app.py). No framework:
// each check prints a line on failure and the process exits 1 if any failed.

import Foundation

nonisolated(unsafe) var failures = 0
func check(_ ok: Bool, _ what: String, line: Int = #line) {
    if !ok { failures += 1; print("FAIL line \(line): \(what)") }
}
func equal<T: Equatable>(_ a: T, _ b: T, _ what: String, line: Int = #line) {
    if a != b { failures += 1; print("FAIL line \(line): \(what): \(a) != \(b)") }
}

let cal: Calendar = {
    var c = Calendar(identifier: .gregorian)
    c.timeZone = TimeZone(identifier: "America/Chicago")!
    return c
}()
func at(_ iso: String, _ hour: Int, _ minute: Int = 0) -> Date {
    let d = Day(iso: iso, calendar: cal)!
    return d.date(hour: hour, calendar: cal).addingTimeInterval(Double(minute) * 60)
}
func day(_ iso: String) -> Day { Day(iso: iso, calendar: cal)! }

@main
struct Tests {
    @MainActor static func main() async {
        days()
        answer()
        words()
        await statedTimes()
        await refused()
        await seen()
        await testNotices()
        await otherIds()
        whenToAsk()
        silence()
        login()
        copies()
        oneSummary()
        theLog()
        addresses()
        quickAdd()
        state()
        print(failures == 0 ? "ok" : "\(failures) failed")
        exit(failures == 0 ? 0 : 1)
    }

    static func days() {
        equal(day("2027-01-05").iso, "2027-01-05", "iso round trip")
        check(Day(iso: "2027-02-30", calendar: cal) == nil, "no Feb 30")
        check(Day(iso: "soon", calendar: cal) == nil, "text is no day")
        equal(Day(iso: "2027-01-05T10:00:00Z", calendar: cal), day("2027-01-05"), "date-time head")
        equal(day("2027-03-01").days(to: day("2027-03-15"), calendar: cal), 14, "days to")
        equal(day("2027-03-13").days(to: day("2027-03-15"), calendar: cal), 2, "across DST")
        equal(day("2026-12-30").adding(days: 7, calendar: cal), day("2027-01-06"), "adding")
        equal(day("2027-01-05").adding(days: -7, calendar: cal), day("2026-12-29"), "subtracting")
        check(day("2027-01-05") < day("2027-01-06") && day("2026-12-31") < day("2027-01-01"), "order")
    }

    static func answer() {
        let said = parseAnnouncements(Data("""
        {"own":[{"id":"p","title":"Prize","open":"item=p","was":["old"],"added":false,
                 "dates":[{"day":"2027-01-10","at":"2027-01-10T23:59:00-12:00","section":"To do"},
                          {"day":"2027-01-14","at":null,"section":"To do"},{"day":"soon"}]},
                {"id":"q","title":"Camp","open":"todo","was":[],"added":true,
                 "dates":[{"day":"2027-01-12","at":null,"section":"Applications"}]},
                {"id":"r","title":"No day","dates":[]},{"title":"no id","dates":[{"day":"2027-01-10"}]}],
         "closing":[{"id":"c","title":"C","day":"2027-01-08","at":null}],"summary":"weekly","login":false,
         "notice":"Damaged."}
        """.utf8), calendar: cal)
        equal(said, Announcements(
            own: [Reminder(id: "p", title: "Prize",
                           dates: [Due(day: day("2027-01-10"), at: at("2027-01-11", 5, 59), section: "To do"),
                                   Due(day: day("2027-01-14"), section: "To do")],
                           open: "item=p", was: ["old"]),
                  Reminder(id: "q", title: "Camp", dates: [Due(day: day("2027-01-12"), section: "Applications")],
                           open: "todo", added: true)],
            closing: [Closing(key: "c|2027-01-08", title: "C")], summary: .weekly, login: false,
            notice: "Damaged."), "read")
        check(parseAnnouncements(Data("nope".utf8)) == nil, "garbage")
        check(parseAnnouncements(Data("{\"own\":[]}".utf8)) == nil, "half an answer is none")
        let bare = parseAnnouncements(Data("{\"own\":[],\"closing\":[],\"summary\":\"x\"}".utf8))
        check(bare?.summary == .daily && bare?.login == true, "daily, and with the Mac, unless it is said")
        check(instant("2027-01-10T23:59:00.500-06:00") != nil && instant("2027-01-10T23:59") == nil,
              "a moment has a zone")
    }

    static func prize(_ id: String = "a", _ on: String = "2027-01-10", at moment: String? = nil,
                      was: [String] = [], added: Bool = false) -> Reminder {
        Reminder(id: id, title: id.uppercased(),
                 dates: [Due(day: day(on), at: moment.map { instant($0)! }, section: "To do")],
                 open: "item=\(id)", was: was, added: added)
    }

    /// One check at `now` by an app that was running: what it says, and its log. The stories over days are
    /// in tests/test_notices.py.
    @MainActor static func oneCheck(_ list: [Reminder], _ now: Date, _ log: inout NoticeLog,
                                 refusing: Set<String> = [], keeps: Bool = true) async -> [String] {
        var said: [String] = []
        log = await carryOut(
            plan(list, log: log, pending: Set(log.planned.keys), now: now, calendar: cal),
            log: log, today: Day(now, calendar: cal), calendar: cal,
            post: { n in
                if refusing.contains(n.title) { return false }
                said.append(n.title + ": " + n.body)
                return true
            },
            schedule: { _ in keeps }, cancel: { _ in })
        return said
    }

    /// The program states the time: the last reminder comes on the last morning that leaves time to
    /// act, wherever the program is, and never after it closed.
    @MainActor static func statedTimes() async {
        func said(_ moment: String, _ now: Date) async -> [String] {
            var log = NoticeLog(url: nil)
            log.add(["a|2027-01-10|7", "a|2027-01-10|2"], today: day("2027-01-08"), calendar: cal)
            return await oneCheck([prize("a", at: moment)], now, &log)
        }
        // Jan 10, 8:00 in London is 2:00 at night here
        let london = "2027-01-10T08:00:00+00:00"
        equal(await said(london, at("2027-01-09", 9)), ["A: Due tomorrow, Sun Jan 10, 2:00 AM"], "London")
        equal(await said(london, at("2027-01-10", 9)), [], "never after it closed")
        let ten = "2027-01-10T10:59:00-06:00"
        equal(await said(ten, at("2027-01-09", 9)), ["A: Due tomorrow, Sun Jan 10, 10:59 AM"], "two hours are not enough")
        let noon = "2027-01-10T12:00:00-06:00"
        equal(await said(noon, at("2027-01-09", 9)), [], "noon")
        equal(await said(noon, at("2027-01-10", 9)), ["A: Due today, Sun Jan 10, 12:00 PM"], "leaves a morning")
        equal(await said(noon, at("2027-01-10", 12, 1)), [], "woken after noon: over")
        // "anywhere on Earth" ends at 5:59 the next morning here
        let aoe = "2027-01-10T23:59:00-12:00"
        equal(await said(aoe, at("2027-01-10", 9)), ["A: Due tomorrow, Mon Jan 11, 5:59 AM"], "AoE")
        equal(await said(aoe, at("2027-01-11", 1)), ["A: Due today, Mon Jan 11, 5:59 AM"], "no morning is left: now")
        equal(await said("2027-01-10T00:00:00-05:00", at("2027-01-09", 9)),
              ["A: Due today, Sat Jan 9, 11:00 PM"], "midnight as the day begins")
    }

    static func words() {
        let on = Due(day: day("2027-01-10"))
        func text(_ iso: String) -> String { whenText(on, today: day(iso), calendar: cal) }
        equal(text("2027-01-03"), "Due in 7 days, Sun Jan 10", "a week")
        equal(text("2027-01-09"), "Due tomorrow, Sun Jan 10", "tomorrow")
        equal(text("2027-01-10"), "Due today, Sun Jan 10", "today")
        equal(text("2027-01-11"), "Was due yesterday, Sun Jan 10", "yesterday")
        equal(text("2027-01-13"), "Was due Sun Jan 10", "before")
        check(isQuiet(at("2027-01-10", 22), calendar: cal) && isQuiet(at("2027-01-10", 7, 59), calendar: cal)
              && !isQuiet(at("2027-01-10", 8), calendar: cal) && !isQuiet(at("2027-01-10", 21, 59), calendar: cal),
              "quiet from 22:00 to 8:00")
    }

    /// macOS can refuse a notification: it is tried again, and what was said is never said twice.
    @MainActor static func refused() async {
        let list = [prize("a"), prize("b")]
        var log = NoticeLog(url: nil)
        equal(await oneCheck(list, at("2027-01-10", 9), &log, refusing: ["A"]), ["B: Due today, Sun Jan 10"], "one of two")
        equal(await oneCheck(list, at("2027-01-10", 9, 15), &log, refusing: ["A"]), [], "still")
        equal(await oneCheck(list, at("2027-01-10", 9, 30), &log), ["A: Due today, Sun Jan 10"], "tried again, B not repeated")
        equal(await oneCheck(list, at("2027-01-10", 9, 45), &log), [], "each once")
        // it takes nothing for later: the app says it itself when the time comes
        log = NoticeLog(url: nil)
        equal(await oneCheck(list, at("2027-01-05", 20), &log, keeps: false), [], "promised for the morning")
        check(log.planned.values.allSatisfy { !$0.given }, "and nobody else has it")
        equal(overdue(log, now: at("2027-01-06", 9, 1), calendar: cal).count, 2, "also when the server is silent")
        equal(overdue(log, now: at("2027-01-06", 23), calendar: cal).count, 0, "not at night")
        equal(await oneCheck(list, at("2027-01-06", 9, 1), &log), ["A: Due in 4 days, Sun Jan 10",
                                                               "B: Due in 4 days, Sun Jan 10"], "and kept")
        equal(await oneCheck(list, at("2027-01-06", 9, 25), &log), [], "once")
    }

    /// What was given to macOS counts as said only when somebody knows that it came.
    @MainActor static func seen() async {
        var log = NoticeLog(url: nil)
        _ = await oneCheck([prize()], at("2027-01-07", 20), &log)
        let two = "a|2027-01-10|2", nine = at("2027-01-08", 9)
        func after(_ now: Date, pending: Set<String> = [], delivered: Set<String> = [], look: Date?) -> NoticeLog {
            reckoned(log, pending: pending, delivered: delivered, lastLook: look, now: now,
                     today: Day(now, calendar: cal), calendar: cal)
        }
        let soon = nine.addingTimeInterval(40), before = nine.addingTimeInterval(-30)
        check(after(soon, look: before).sent.contains(two), "the app was running: it came")
        check(after(soon, look: nil).planned[two]?.given == false, "the app just started: nobody knows")
        check(after(soon, look: at("2027-01-07", 22)).planned[two]?.given == false, "nor after a night without it")
        check(after(at("2027-01-08", 14), delivered: [two], look: nil).sent.contains(two), "it stands there: it came")
        check(after(soon, pending: [two], look: before).planned[two]?.given == true, "it is about to come")
        let stuck = after(at("2027-01-08", 9, 20), pending: [two], look: before)
        check(stuck.planned[two]?.given == false, "twenty minutes late: it will not")
        let again = plan([prize()], log: stuck, pending: [two], now: at("2027-01-08", 9, 20), calendar: cal)
        check(again.post.count == 1 && again.cancel.contains(two), "said now, and taken back from macOS")
        // the log is lost: what still stands in Notification Center is known
        let lost = reckoned(NoticeLog(url: nil), pending: [], delivered: [two], lastLook: nil,
                            now: at("2027-01-08", 10), today: day("2027-01-08"), calendar: cal)
        check(plan([prize()], log: lost, pending: [], now: at("2027-01-08", 10), calendar: cal).post.isEmpty,
              "not said twice")
    }

    /// `--test-notices` goes the way of every notice, so that the log shows what became of it.
    @MainActor static func testNotices() async {
        let now = at("2027-01-08", 14), later = now.addingTimeInterval(120)
        let (first, second) = testPair(now, calendar: cal)
        check(first.at == now && second.at == later && first.key != second.key, "one now, one in two minutes")
        var log = NoticeLog(url: nil)
        log.planned = [second.key: Planned(notice: second, given: true)]
        func next(_ when: Date, _ pending: Set<String>, _ delivered: Set<String> = []) -> Plan {
            log = reckoned(log, pending: pending, delivered: delivered, lastLook: nil, now: when,
                           today: Day(when, calendar: cal), calendar: cal)
            return plan([], log: log, pending: pending, now: when, calendar: cal)
        }
        let waits = next(now.addingTimeInterval(20), [second.key])
        check(waits.cancel.isEmpty && waits.waiting.keys.contains(second.key), "a check meanwhile leaves it alone")
        let off = next(later.addingTimeInterval(600), [])
        equal(off.post.map(\.key), [second.key], "the Mac was off: atlr says it itself")
        check(off.post[0].body != second.body, "and that macOS did not")
        log.planned = [second.key: Planned(notice: second, given: true)]
        check(next(later.addingTimeInterval(600), [], [second.key]).post.isEmpty && log.sent == [second.key],
              "it stands in Notification Center: it counts as said")
    }

    @MainActor static func otherIds() async {
        var log = NoticeLog(url: nil)
        log.add(["old|2027-01-10|7"], today: day("2027-01-03"), calendar: cal)
        equal(await oneCheck([prize("new", was: ["old"])], at("2027-01-03", 9), &log), [], "said under an old id")
        check(log.planned.keys.contains("new|2027-01-10|2"), "the next step comes")
    }

    static func whenToAsk() {
        var log = NoticeLog(url: nil)
        let now = at("2027-01-08", 8, 59)
        func ask(_ ago: TimeInterval) -> Bool { shouldAsk(log, checkedAt: now.addingTimeInterval(-ago), now: now) }
        check(!ask(600) && ask(900), "every quarter of an hour")
        let found = steps(prize(), handled: [], promised: [:], now: now, calendar: cal).notices
        log.planned = [found[0].key: Planned(notice: found[0], given: true)]
        check(ask(60) && !ask(30), "a minute before a notice comes")
        log.planned = [:]
        log.silentSince = now
        check(ask(60), "every minute while nobody answers")
    }

    static func silence() {
        var log = NoticeLog(url: nil)
        log.silentSince = at("2027-01-02", 15)
        func said(_ now: Date, _ why: Silence = .down, tries: Int = 5) -> String? {
            silenceNotice(log, why, tries: tries, now: now, calendar: cal)?.body
        }
        check(said(at("2027-01-04", 9), tries: 4) == nil, "the Mac was off, and its server is starting")
        check(said(at("2027-01-03", 14)) == nil, "not before a day is over")
        equal(said(at("2027-01-03", 15)), "atlr’s server has not answered since Sat Jan 2. Nothing is announced.", "then")
        check(said(at("2027-01-03", 23)) == nil, "not at night")
        check(said(at("2027-01-03", 15), .old)!.contains("older than the app: restart it"), "one that was not restarted")
        log.silenceSaid = true
        check(said(at("2027-01-05", 15)) == nil, "once")
        check(Silence.down.words != Silence.old.words, "the menu tells them apart")
    }

    static func login() {
        let home = FileManager.default.temporaryDirectory.appendingPathComponent("atlr-login-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: home) }
        let folder = home.appendingPathComponent("Library/LaunchAgents")
        let app = home.path + "/Applications/atlr.app"
        func set(_ on: Bool, _ path: String) -> Bool { setLogin(on, app: path, folder: folder, home: home.path) }
        func job() -> [String: Any]? {
            (try? Data(contentsOf: folder.appendingPathComponent("com.atelier.app.plist"))).flatMap {
                try? PropertyListSerialization.propertyList(from: $0, format: nil) as? [String: Any]
            }
        }
        check(set(false, app) && job() == nil, "off, and nothing was there")
        check(!set(true, home.path + "/build/atlr.app") && job() == nil, "not for a copy that is not installed")
        check(set(true, app), "on")
        equal(job()?["ProgramArguments"] as? [String], ["/usr/bin/open", "-g", "-a", app, "--args", "--background"],
              "in the menu bar, without a window")
        check(job()?["RunAtLoad"] as? Bool == true && set(true, app), "at login, and written once")
        check(set(false, app) && job() == nil, "off again")
        try? "<plist><dict><key>Label</key><string>other</string></dict></plist>".write(
            to: folder.appendingPathComponent("com.atelier.app.plist"), atomically: true, encoding: .utf8)
        check(!set(false, app) && !set(true, app) && job() != nil, "a file that is not ours is left alone")
    }

    static func copies() {
        let nine = at("2027-01-04", 9), home = "/Users/ada"
        func copy(_ path: String, _ minute: Double, _ pid: Int32) -> Copy {
            Copy(path: path, started: nine.addingTimeInterval(minute * 60), pid: pid)
        }
        let installed = "/Users/ada/Applications/atlr.app", built = "/Users/ada/code/build/atlr.app"
        func stays(_ copies: Copy...) -> Int32? { copyThatStays(copies, home: home)?.pid }
        equal(stays(copy(installed, 0, 9)), 9, "alone")
        equal(stays(copy(installed, 5, 7), copy(installed, 0, 9)), 9, "the first of two")
        equal(stays(copy(built, 5, 7), copy(built, 0, 9)), 9, "also of two that are not installed")
        equal(stays(copy(built, 0, 7), copy(installed, 5, 9)), 9, "the installed one: another may be an old build")
        equal(stays(copy("/Applications/atlr.app", 0, 7), copy(built, -5, 9)), 7, "installed for everybody")
        equal(stays(copy(installed, 0, 9), copy(installed, 0, 7)), 7, "at one moment: both say the same")
        equal(stays(), nil, "none")
    }

    static func oneSummary() {
        func closing(_ names: String...) -> [Closing] {
            names.map { Closing(key: "\($0)|2027-01-08", title: $0) }
        }
        var log = NoticeLog(url: nil)
        func run(_ list: [Closing], _ now: Date, _ how: Frequency = .daily) -> String? {
            guard let step = summary(Announcements(closing: list, summary: how), log: log, now: now,
                                     calendar: cal) else { return nil }
            log.summaryDay = step.day
            if step.notice != nil { log.summarised.formUnion(list.map(\.key)) }
            return step.notice?.body
        }
        let four = closing("A", "B", "C", "D")
        check(run(four, at("2027-01-03", 7)) == nil && log.summaryDay == day("2027-01-02"),
              "started before 9:00: today is still open")
        check(run(four, at("2027-01-03", 9)) != nil, "and said")
        log = NoticeLog(url: nil)
        check(run(four, at("2027-01-04", 20)) == nil, "the first time waits for the morning")
        check(run(four, at("2027-01-05", 8, 59)) == nil, "not before 9:00")
        equal(run(four, at("2027-01-05", 9)), "Closing this week, not on your list: A, B, C and 1 more", "one line")
        check(run(closing("E"), at("2027-01-05", 15)) == nil, "once a day")
        check(run(four, at("2027-01-06", 9)) == nil, "nothing new")
        check(summary(Announcements(closing: closing("Z")), log: log, now: at("2027-01-07", 22), calendar: cal) == nil,
              "not at night, and the day is still open")
        equal(run(closing("A", "B", "E"), at("2027-01-07", 11)),
              "Closing this week, not on your list: E, A and B", "what is new comes first")
        check(run(closing("F"), at("2027-01-08", 9), .off) == nil, "off")
        // Jan 8 is a Friday, Jan 11 a Monday
        check(run(closing("F"), at("2027-01-08", 9), .weekly) == nil, "weekly: not this week again")
        check(run(closing("F"), at("2027-01-11", 8), .weekly) == nil, "Monday, not before 9:00")
        equal(run(closing("F"), at("2027-01-12", 10), .weekly), "Closing this week, not on your list: F",
              "the Mac was off on Monday")
        check(run(closing("G"), at("2027-01-17", 10), .weekly) == nil, "Sunday still belongs to that week")
        equal(listed(["Tidewater Kite Research program (kites and boats), Spring 2027", "LURS at Lakeshore, Summer 2027",
                      "HackTern 2027: Code for Kites"]),
              "Tidewater Kite Research program, LURS at Lakeshore and HackTern 2027: Code for Kites",
              "what stands in brackets or after a comma goes")
        equal(listed(["Harbor-Island Student Conference on Kites and Lighthouse 2027"]),
              "Harbor-Island Student Conference on Kites and…", "a long name is cut at a word")
        equal(listed(["X, Y and Z"]), "X, Y and Z", "unless too little is left")
        equal(listed([]), "", "none")
        equal(listed(["A", "B"]), "A and B", "two")
    }

    static func theLog() {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("atlr-test-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let file = dir.appendingPathComponent("sub/sent.json")
        var log = NoticeLog(url: file, calendar: cal)
        check(log.sent.isEmpty, "starts empty")
        let waits = steps(prize(), handled: [], promised: [:], now: at("2027-01-02", 12), calendar: cal).notices
        log.planned = [waits[0].key: Planned(notice: waits[0], given: true)]
        log.summaryDay = day("2027-01-02")
        log.summarised = ["x|2027-01-08", "gone|2026-10-01"]
        log.silentSince = at("2027-01-01", 9)
        log.silenceSaid = true
        log.add(["a|2027-01-10|7", "old|2026-10-01|0", "odd-key"], today: day("2027-01-02"), calendar: cal)
        equal(log.sent, ["a|2027-01-10|7", "odd-key"], "old steps pruned, odd ones kept")
        equal(log.summarised, ["x|2027-01-08"], "old programs too")
        let again = NoticeLog(url: file, calendar: cal)
        check(again.sent == log.sent && again.planned == log.planned && again.summaryDay == log.summaryDay
              && again.summarised == log.summarised && again.silentSince == log.silentSince && again.silenceSaid,
              "survives a restart")
        func mode(_ u: URL) -> Int {
            ((try? FileManager.default.attributesOfItem(atPath: u.path)[.posixPermissions]) as? Int) ?? -1
        }
        equal(mode(file), 0o600, "log file is private")
        equal(mode(file.deletingLastPathComponent()), 0o700, "log folder is private")
        try? "[\"a|2027-01-10|7\"]".write(to: file, atomically: true, encoding: .utf8)
        equal(NoticeLog(url: file).sent, ["a|2027-01-10|7"], "the log of the app before this one")
        try? "not json".write(to: file, atomically: true, encoding: .utf8)
        check(NoticeLog(url: file).sent.isEmpty, "a damaged file reads as empty")
    }

    static func addresses() {
        let base = URL(string: "http://127.0.0.1:8765/")!
        equal(pageURL("item=manual:k1%20x%26y", base: base)?.absoluteString,
              "http://127.0.0.1:8765/#item=manual:k1%20x%26y", "an item")
        equal(pageURL("deadlines", base: base)?.absoluteString, "http://127.0.0.1:8765/#deadlines", "a page")
        check(Permission.granted.words == nil && Permission.unasked.words == nil, "nothing to say")
        check(Permission.denied.words!.contains("off") && Permission.unanswered.words!.contains("wait"), "said")
    }

    static func quickAdd() {
        let today = day("2026-12-19")
        func parse(_ a: String, _ d: String = "", _ n: String = "") -> Result<QuickEntry, QuickAddError> {
            parseQuickAdd(first: a, date: d, note: n, today: today, calendar: cal)
        }
        equal(try? parse("Summer REU", "2027-01-31", " ask Dr. K \n").get(),
              QuickEntry(title: "Summer REU", url: "", due: day("2027-01-31"), note: "ask Dr. K"),
              "title, date, note")
        equal(try? parse("https://www.example.edu/programs/summer-research-program.html").get(),
              QuickEntry(title: "Summer research program (example.edu)",
                         url: "https://www.example.edu/programs/summer-research-program.html",
                         due: nil, note: ""), "a link alone is named from its address")
        equal(try? parse("Summer REU https://x.edu/a").get(),
              QuickEntry(title: "Summer REU", url: "https://x.edu/a", due: nil, note: ""),
              "title and link")
        equal(try? parse("https://x.edu/").get().title, "x.edu", "host only")
        equal(try? parse("https://x.edu/12").get().title, "x.edu", "digits are no name")
        equal(try? parse("javascript:alert(1) thing").get().url, "", "only web links")
        equal(parse("   "), .failure(.empty), "empty")
        equal(parse("x", "someday"), .failure(.badDate("someday")), "bad date")
        equal(parse(String(repeating: "t", count: 301)), .failure(.tooLong("title")), "long title")
        equal(parse("t https://x.edu/" + String(repeating: "a", count: 2000)),
              .failure(.tooLong("link")), "long link")
        equal(parse("t", "", String(repeating: "n", count: 5001)), .failure(.tooLong("note")),
              "long note")
        equal(QuickAddError.empty.errorDescription, "Type a title or paste a link.", "message")
        check(QuickAddError.badDate("q").errorDescription!.contains("q"), "date message")
        check(QuickAddError.tooLong("note").errorDescription!.contains("note"), "long message")

        func d(_ s: String) -> Day? { parseUserDay(s, today: today, calendar: cal) }
        equal(d("2027-01-31"), day("2027-01-31"), "iso")
        equal(d("1/31"), day("2027-01-31"), "m/d rolls to next year")
        equal(d("12/25"), day("2026-12-25"), "m/d this year")
        equal(d("12/19"), day("2026-12-19"), "today itself is not past")
        equal(d("1/31/27"), day("2027-01-31"), "m/d/yy")
        equal(d("1/31/2027"), day("2027-01-31"), "m/d/yyyy")
        equal(d("Jan 31"), day("2027-01-31"), "Mon d")
        equal(d("January 31, 2027"), day("2027-01-31"), "Month d, yyyy")
        equal(d("31 jan"), day("2027-01-31"), "d Mon")
        equal(d("Dec 25 2026"), day("2026-12-25"), "Mon d yyyy")
        equal(d("today"), today, "today")
        equal(d("Tomorrow"), day("2026-12-20"), "tomorrow")
        check(d("2/30") == nil && d("13/1") == nil && d("1/1/x") == nil, "impossible dates")
        check(d("Jan") == nil && d("hello world") == nil && d("") == nil, "not dates")
        check(d("Jan 5 xx") == nil && d("2027-13-01") == nil && d("1/2/3/4") == nil, "more junk")
        check(d("2/29") == nil, "Feb 29 2027 does not exist")
    }

    static func state() {
        let now = at("2026-12-19", 12)
        let entry = QuickEntry(title: "Summer REU", url: "https://x.edu/a", due: day("2027-01-31"),
                               note: "ask")
        let id = newEntryID(now: now, random: 35)
        check(id.hasPrefix("manual:") && id.hasSuffix("z"), "id shape")
        let fresh = try! addingEntry(entry, id: id, now: now, to: nil)
        let items = fresh["items"] as! [String: Any]
        let rec = items[id] as! [String: Any]
        check(rec["star"] as? Bool == true && rec["due"] as? String == "2027-01-31"
              && rec["note"] as? String == "ask", "starred with its date and note")
        let manual = fresh["manual"] as! [[String: Any]]
        equal(manual.first?["kind"] as? String, "other", "kind other")
        equal(manual.first?["title"] as? String, "Summer REU", "title")
        check((manual.first?["added"] as? String)?.hasSuffix("Z") == true, "UTC stamp")
        equal(fresh["version"] as? Int, 2, "version")

        let before: [String: Any] = [
            "version": 2, "items": ["x": ["star": true]], "manual": [["id": "manual:old"]],
            "lenses": [["id": "l"]],
        ]
        let after = try! addingEntry(
            QuickEntry(title: "T", url: "", due: nil, note: ""), id: "manual:n", now: now, to: before)
        equal((after["manual"] as! [Any]).count, 2, "appended")
        check(after["lenses"] != nil && (after["items"] as! [String: Any])["x"] != nil,
              "everything else kept")
        let bare = (after["items"] as! [String: Any])["manual:n"] as! [String: Any]
        check(bare["due"] == nil && bare["note"] == nil, "no date and no note are left out")
        check(JSONSerialization.isValidJSONObject(after), "serialisable")

        let partial = try! addingEntry(entry, id: id, now: now, to: ["version": 2])
        check((partial["manual"] as! [Any]).count == 1, "state without lists")
        let full = (0..<manualLimit).map { ["id": "manual:\($0)"] }
        do { _ = try addingEntry(entry, id: id, now: now, to: ["version": 2, "manual": full]); check(false, "limit") }
        catch { equal(error as? SaveError, .tooMany, "limit error") }
        do { _ = try addingEntry(entry, id: id, now: now, to: ["version": 2, "manual": "x"]); check(false, "bad") }
        catch { equal(error as? SaveError, .unreadable, "unreadable error") }
        check(SaveError.tooMany.errorDescription!.contains("500"), "limit message")
        check(SaveError.unreadable.errorDescription != nil, "unreadable message")
    }
}
