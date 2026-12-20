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
    static func main() {
        days()
        catalogAndTracking()
        which()
        when()
        sentLog()
        deepLink()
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

    static let catalogJSON = """
    {"items": [
     {"id":"a","title":"Open and starred","type":"funding","deadline":"2027-01-10","deadline_kind":"real"},
     {"id":"b","title":"Pick","type":"position","deadline":"2027-01-10","deadline_kind":"real","rec_level":"red"},
     {"id":"c","title":"Verified pick","type":"funding","deadline":"2027-01-12","verified":{"note":"x"}},
     {"id":"d","title":"Not recommended","type":"funding","deadline":"2027-01-12","rec_level":"none"},
     {"id":"e","title":"Placeholder date","type":"funding","deadline":"2027-01-02","deadline_kind":"placeholder","rec_level":"red"},
     {"id":"f","title":"Professor","type":"lab","deadline":"2027-01-10","deadline_kind":"real"},
     {"id":"g","title":"Past","type":"funding","deadline":"2027-01-10","status":"past","rec_level":"red"},
     {"id":"h","title":"Application","type":"funding","deadline":"2027-01-10","application":true,"rec_level":"red"},
     {"id":"i","title":"Talk","type":"event","deadline":"2027-01-10","rec_level":"red"},
     {"id":"j","title":"Dismissed by you","type":"funding","deadline":"2027-01-10","rec_level":"red"},
     {"id":"k","title":"Done","type":"funding","deadline":"2027-01-10"},
     {"id":"l","title":"No date, target set","type":"funding","deadline":null,"deadline_kind":"none"},
     {"id":"m","title":"Placeholder, target set","type":"funding","deadline":"2027-01-02","deadline_kind":"placeholder"},
     {"id":"n","title":"Submitted","type":"funding","deadline":"2027-01-10"},
     {"id":"o","title":"Starred talk","type":"event","deadline":"2027-01-10","deadline_kind":"real"},
     {"id":"","title":"no id"}
    ]}
    """
    static let stateJSON = """
    {"version":2,"items":{
     "a":{"star":true},"j":{"nfm":true},"k":{"star":true,"done":true},
     "l":{"star":true,"due":"2027-01-20"},"m":{"star":true,"due":"2027-01-21"},
     "n":{"star":true,"app":"applied"},"o":{"star":true},"f":{"star":true}},
     "manual":[{"id":"manual:x","title":"My own","kind":"other","url":"","added":"2026-12-19T10:00:00Z"},
               {"id":"manual:p","title":"A person","kind":"person","url":"","added":"2026-12-19T10:00:00Z"},
               {"id":"manual:q","title":"No target","kind":"other","url":"","added":"2026-12-19T10:00:00Z"}]}
    """
    static var stateWithManual: Data {
        var s = stateJSON
        s = s.replacingOccurrences(of: "\"o\":{\"star\":true},", with:
            "\"o\":{\"star\":true},\"manual:x\":{\"star\":true,\"due\":\"2027-01-08\"},\"manual:p\":{\"star\":true,\"due\":\"2027-01-08\"},\"manual:q\":{\"star\":true},")
        return Data(s.utf8)
    }

    static func catalogAndTracking() {
        let items = parseCatalog(Data(catalogJSON.utf8), calendar: cal)
        equal(items.count, 15, "the item without an id is dropped")
        check(items[1].recommended && items[2].recommended, "rec_level and verified recommend")
        check(!items[3].recommended, "rec_level none does not")
        check(items[4].placeholderDate, "placeholder flagged")
        check(parseCatalog(Data("nope".utf8)).isEmpty, "garbage is no catalog")
        check(parseCatalog(Data("{}".utf8)).isEmpty, "no items key")
        let t = parseTracking(stateWithManual, calendar: cal)
        equal(t.records["l"]?.due, day("2027-01-20"), "due read")
        check(t.records["k"]?.done == true && t.records["j"]?.nfm == true, "flags read")
        equal(t.records["n"]?.app, "applied", "app read")
        equal(t.manual.count, 3, "manual read")
        check(parseTracking(nil) == Tracking(), "no state")
        check(parseTracking(Data("[]".utf8)) == Tracking(), "state is not an object")
    }

    static func which() {
        let items = parseCatalog(Data(catalogJSON.utf8), calendar: cal)
        let t = parseTracking(stateWithManual, calendar: cal)
        let list = candidates(catalog: items, tracking: t)
        let byID = Dictionary(uniqueKeysWithValues: list.map { ($0.id, $0) })
        equal(Set(byID.keys), ["a", "b", "c", "l", "m", "o", "manual:x"], "the tracked and picked")
        equal(byID["a"]?.origin, .todo, "starred is To do")
        equal(byID["b"]?.origin, .recommended, "pick is Recommended")
        equal(byID["l"]?.day, day("2027-01-20"), "target date when the program has none")
        equal(byID["m"]?.day, day("2027-01-21"), "target date beats a placeholder")
        equal(byID["manual:x"]?.day, day("2027-01-08"), "own entry uses its target date")
        check(byID["manual:p"] == nil && byID["manual:q"] == nil, "no people, no date")
        check(byID["e"] == nil, "an unstarred placeholder is no deadline")
    }

    static func when() {
        let c = [Candidate(id: "a", title: "Prize", day: day("2027-01-10"), origin: .todo)]
        func run(_ now: Date, _ sent: Set<String> = []) -> (send: [Notice], mark: Set<String>) {
            dueNotices(c, sent: sent, now: now, calendar: cal)
        }
        check(run(at("2027-01-02", 23, 59)).send.isEmpty, "nothing before 9:00 seven days out")
        let seven = run(at("2027-01-03", 9))
        equal(seven.send.count, 1, "seven days out at 9:00")
        equal(seven.send.first?.body, "Due in 7 days, Sun Jan 10", "seven-day text")
        equal(seven.send.first?.subtitle, "To do", "origin shown")
        equal(seven.mark, ["a|2027-01-10|7"], "its key")
        check(run(at("2027-01-03", 15), seven.mark).send.isEmpty, "once only")
        check(run(at("2027-01-07", 8, 59), seven.mark).send.isEmpty, "not before the next step")
        equal(run(at("2027-01-08", 9), seven.mark).send.first?.body, "Due in 2 days, Sun Jan 10",
              "two days out")
        let day2 = run(at("2027-01-08", 9), seven.mark)
        equal(run(at("2027-01-09", 12), seven.mark.union(day2.mark)).send.count, 0, "quiet between")
        equal(run(at("2027-01-10", 9), seven.mark.union(day2.mark)).send.first?.body, "Due today",
              "the morning of")
        equal(run(at("2027-01-10", 9, 1), ["a|2027-01-10|7", "a|2027-01-10|2", "a|2027-01-10|0"])
            .send.count, 0, "all three done")
        // The app was not running: only the latest step is announced, earlier ones are retired.
        let late = run(at("2027-01-09", 10))
        equal(late.send.count, 1, "one notice after a gap")
        equal(late.send.first?.body, "Due tomorrow", "latest step, real days left")
        equal(late.mark, ["a|2027-01-10|7", "a|2027-01-10|2"], "earlier steps retired")
        equal(run(at("2027-01-09", 10), late.mark).send.count, 0, "and not repeated")
        // Newly starred three days out: the 7-day step is already past, the notice says 3 days.
        equal(run(at("2027-01-07", 10)).send.first?.body, "Due in 3 days, Sun Jan 10", "late star")
        check(run(at("2027-01-11", 9)).send.isEmpty, "never after the day")
        check(run(at("2027-01-11", 9)).mark.isEmpty, "and nothing recorded")
        // A moved deadline is a new notice.
        let moved = [Candidate(id: "a", title: "Prize", day: day("2027-01-17"), origin: .recommended)]
        equal(dueNotices(moved, sent: seven.mark, now: at("2027-01-10", 9), calendar: cal)
            .send.count, 1, "new date, new notice")
        equal(whenText(1, day("2027-01-10"), calendar: cal), "Due tomorrow", "tomorrow")
    }

    static func sentLog() {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("atlr-test-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let file = dir.appendingPathComponent("sub/sent.json")
        var log = SentLog(url: file)
        check(log.keys.isEmpty, "starts empty")
        log.add(["a|2027-01-10|7", "old|2026-10-01|0", "odd-key"], today: day("2026-12-19"),
                calendar: cal)
        equal(log.keys, ["a|2027-01-10|7", "odd-key"], "old keys pruned, odd ones kept")
        equal(SentLog(url: file).keys, log.keys, "survives a restart")
        func mode(_ u: URL) -> Int {
            ((try? FileManager.default.attributesOfItem(atPath: u.path)[.posixPermissions]) as? Int) ?? -1
        }
        equal(mode(file), 0o600, "log file is private")
        equal(mode(file.deletingLastPathComponent()), 0o700, "log folder is private")
        try? "not json".write(to: file, atomically: true, encoding: .utf8)
        check(SentLog(url: file).keys.isEmpty, "a damaged file reads as empty")
        var memory = SentLog(url: nil)
        memory.add(["x|2027-01-10|0"], today: day("2026-12-19"), calendar: cal)
        equal(memory.keys.count, 1, "no file is fine")
    }

    static func deepLink() {
        let base = URL(string: "http://127.0.0.1:8765/")!
        equal(itemURL("abc123", base: base)?.absoluteString, "http://127.0.0.1:8765/#item=abc123",
              "plain id")
        equal(itemURL("manual:k1 x&y", base: base)?.absoluteString,
              "http://127.0.0.1:8765/#item=manual:k1%20x%26y", "encoded id")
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
