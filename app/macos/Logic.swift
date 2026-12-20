// atlr's testable logic, Foundation only (no AppKit): which deadlines to notify about and when,
// the persisted "already sent" log, and how a quick-add entry becomes a change to the saved
// tracking state. The rules mirror site/app.js (sectionOf, rowDate, REC_NONE); the tests are in
// app/macos/tests/logic_tests.swift (run with app/macos/test.sh).

import Foundation

// MARK: days

/// A calendar day with no time zone attached ("2027-01-05").
struct Day: Hashable, Comparable, Sendable {
    let year: Int, month: Int, day: Int

    init(year: Int, month: Int, day: Int) {
        self.year = year
        self.month = month
        self.day = day
    }

    /// "YYYY-MM-DD", or an ISO date-time whose first ten characters are that (the site's
    /// parseDay reads the same way). Impossible days (2027-02-30) are refused.
    init?(iso: String, calendar: Calendar = .current) {
        let s = iso.trimmingCharacters(in: .whitespaces)
        guard s.count >= 10 else { return nil }
        let head = Array(s.prefix(10))
        guard head[4] == "-", head[7] == "-",
              let y = Int(String(head[0..<4])), let m = Int(String(head[5..<7])),
              let d = Int(String(head[8..<10])) else { return nil }
        self.init(checked: y, m, d, calendar: calendar)
    }

    init?(checked y: Int, _ m: Int, _ d: Int, calendar: Calendar = .current) {
        var c = DateComponents()
        c.year = y; c.month = m; c.day = d
        guard y >= 1, let date = calendar.date(from: c) else { return nil }
        let back = calendar.dateComponents([.year, .month, .day], from: date)
        guard back.year == y, back.month == m, back.day == d else { return nil }
        self.init(year: y, month: m, day: d)
    }

    init(_ date: Date, calendar: Calendar = .current) {
        let c = calendar.dateComponents([.year, .month, .day], from: date)
        self.init(year: c.year!, month: c.month!, day: c.day!)
    }

    var iso: String { String(format: "%04d-%02d-%02d", year, month, day) }

    func date(hour: Int = 0, calendar: Calendar = .current) -> Date {
        var c = DateComponents()
        c.year = year; c.month = month; c.day = day; c.hour = hour
        return calendar.date(from: c)!
    }

    func adding(days n: Int, calendar: Calendar = .current) -> Day {
        Day(calendar.date(byAdding: .day, value: n, to: date(hour: 12, calendar: calendar))!,
            calendar: calendar)
    }

    /// Whole days from `self` to `other` (positive when `other` is later).
    func days(to other: Day, calendar: Calendar = .current) -> Int {
        calendar.dateComponents([.day], from: date(hour: 12, calendar: calendar),
                                to: other.date(hour: 12, calendar: calendar)).day!
    }

    static func < (a: Day, b: Day) -> Bool { (a.year, a.month, a.day) < (b.year, b.month, b.day) }
}

// MARK: the data the site shows

/// One program from data.json, reduced to what the notifications need.
struct CatalogItem: Sendable, Equatable {
    var id: String
    var title: String
    var type: String
    var status: String
    var deadline: Day?
    var placeholderDate: Bool
    var recommended: Bool
    var application: Bool
}

/// The person's saved record for one item (the fields of state v2 that matter here).
struct Record: Sendable, Equatable {
    var star = false, done = false, nfm = false
    var app = ""
    var due: Day?
}

struct Tracking: Sendable, Equatable {
    var records: [String: Record] = [:]
    var manual: [CatalogItem] = []
}

/// site/app.js REC_NONE: values of rec_level that mean "not recommended".
let recommendNone: Set<String> = ["none", "no", "skip", "hidden", "false"]

func parseCatalog(_ data: Data, calendar: Calendar = .current) -> [CatalogItem] {
    guard let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          let items = root["items"] as? [[String: Any]] else { return [] }
    return items.compactMap { raw in
        guard let id = raw["id"] as? String, !id.isEmpty else { return nil }
        let type = raw["type"] as? String ?? ""
        let level = (raw["rec_level"] as? String ?? "").lowercased()
        let recommended = (!level.isEmpty && !recommendNone.contains(level))
            || !(raw["verified"] is NSNull || raw["verified"] == nil)
        return CatalogItem(
            id: id, title: raw["title"] as? String ?? id, type: type,
            status: raw["status"] as? String ?? "",
            deadline: (raw["deadline"] as? String).flatMap { Day(iso: $0, calendar: calendar) },
            placeholderDate: raw["deadline_kind"] as? String == "placeholder",
            recommended: recommended, application: raw["application"] as? Bool ?? false)
    }
}

func parseTracking(_ data: Data?, calendar: Calendar = .current) -> Tracking {
    guard let data,
          let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
        return Tracking()
    }
    var out = Tracking()
    for (id, value) in root["items"] as? [String: Any] ?? [:] {
        guard let r = value as? [String: Any] else { continue }
        out.records[id] = Record(
            star: r["star"] as? Bool ?? false, done: r["done"] as? Bool ?? false,
            nfm: r["nfm"] as? Bool ?? false, app: r["app"] as? String ?? "",
            due: (r["due"] as? String).flatMap { Day(iso: $0, calendar: calendar) })
    }
    for raw in root["manual"] as? [[String: Any]] ?? [] {
        guard let id = raw["id"] as? String else { continue }
        out.manual.append(CatalogItem(
            id: id, title: raw["title"] as? String ?? id, type: raw["kind"] as? String ?? "other",
            status: "", deadline: nil, placeholderDate: false, recommended: false,
            application: false))
    }
    return out
}

// MARK: which items count

enum Origin: String, Sendable { case todo = "To do", recommended = "Recommended" }

struct Candidate: Sendable, Equatable {
    var id: String
    var title: String
    var day: Day
    var origin: Origin
}

/// Applications that are already in (the site's APP_CYCLE past "working"): nothing left to remind.
let submittedStages: Set<String> = ["applied", "interview", "decision"]

/// The To do items you are tracking (starred, not done, not dismissed, not yet submitted) and
/// the Recommended picks, each with its date: the program's own deadline when it is a real one,
/// else the target date you set. Professors (labs) are left out (their dates are follow-ups,
/// which the site shows itself); talks only when starred; past and dismissed programs never.
func candidates(catalog: [CatalogItem], tracking: Tracking) -> [Candidate] {
    var out: [Candidate] = []
    for item in catalog + tracking.manual {
        let isManual = tracking.manual.contains { $0.id == item.id }
        if isManual ? item.type == "person" : item.type == "lab" { continue }
        if item.status == "past" || item.status == "dismissed" { continue }
        let r = tracking.records[item.id] ?? Record()
        if r.nfm || r.done || submittedStages.contains(r.app) { continue }
        let own = (item.placeholderDate || isManual) ? nil : item.deadline
        guard let day = own ?? r.due else { continue }
        if r.star {
            out.append(Candidate(id: item.id, title: item.title, day: day, origin: .todo))
        } else if !isManual, !item.application, r.app.isEmpty, item.recommended,
                  item.type != "event", own != nil {
            out.append(Candidate(id: item.id, title: item.title, day: day, origin: .recommended))
        }
    }
    return out
}

// MARK: when to notify

/// Notified 7 days before, 2 days before and on the morning of the deadline, at 9:00.
let leadDays = [7, 2, 0]
let notifyHour = 9

struct Notice: Equatable, Sendable {
    var id: String
    var title: String
    var subtitle: String
    var body: String
    var key: String
}

/// The notices to send now, and every key to record as handled (the sent ones plus earlier steps
/// that were skipped because the app was not running then: only the most urgent step that is
/// due is announced, once). `sent` holds the keys already handled.
func dueNotices(_ list: [Candidate], sent: Set<String>, now: Date,
                calendar: Calendar = .current) -> (send: [Notice], mark: Set<String>) {
    let today = Day(now, calendar: calendar)
    var send: [Notice] = []
    var mark = Set<String>()
    for c in list {
        let left = today.days(to: c.day, calendar: calendar)
        if left < 0 { continue }
        let reached = leadDays.filter { lead in
            now >= c.day.adding(days: -lead, calendar: calendar)
                .date(hour: notifyHour, calendar: calendar)
        }
        guard let urgent = reached.min() else { continue }
        let keys = reached.map { "\(c.id)|\(c.day.iso)|\($0)" }
        let newKeys = Set(keys).subtracting(sent)
        guard !newKeys.isEmpty else { continue }
        mark.formUnion(newKeys)
        if newKeys.contains("\(c.id)|\(c.day.iso)|\(urgent)") {
            send.append(Notice(
                id: c.id, title: c.title, subtitle: c.origin.rawValue,
                body: whenText(left, c.day, calendar: calendar),
                key: "\(c.id)|\(c.day.iso)|\(urgent)"))
        }
    }
    return (send, mark)
}

func whenText(_ left: Int, _ day: Day, calendar: Calendar = .current) -> String {
    if left == 0 { return "Due today" }
    if left == 1 { return "Due tomorrow" }
    let f = DateFormatter()
    f.calendar = calendar
    f.locale = Locale(identifier: "en_US_POSIX")
    f.dateFormat = "EEE MMM d"
    return "Due in \(left) days, \(f.string(from: day.date(hour: 12, calendar: calendar)))"
}

/// The deep link a notification opens: the site's "#item=<id>" address.
func itemURL(_ id: String, base: URL) -> URL? {
    guard var parts = URLComponents(url: base, resolvingAgainstBaseURL: false) else { return nil }
    var allowed = CharacterSet.urlFragmentAllowed
    allowed.remove(charactersIn: "&=#+%")
    guard let enc = id.addingPercentEncoding(withAllowedCharacters: allowed) else { return nil }
    parts.percentEncodedFragment = "item=" + enc
    return parts.url
}

// MARK: the sent log

/// Keys already handled, kept in a JSON file so a restart never repeats a notice. Keys of days
/// more than 30 days past are dropped when it is saved.
struct SentLog: Sendable {
    private(set) var keys: Set<String>
    let url: URL?

    init(url: URL?) {
        self.url = url
        if let url, let data = try? Data(contentsOf: url),
           let list = try? JSONDecoder().decode([String].self, from: data) {
            keys = Set(list)
        } else {
            keys = []
        }
    }

    mutating func add(_ new: Set<String>, today: Day, calendar: Calendar = .current) {
        keys.formUnion(new)
        keys = keys.filter { key in
            let parts = key.split(separator: "|")
            guard parts.count == 3, let d = Day(iso: String(parts[1]), calendar: calendar)
            else { return true }
            return d.days(to: today, calendar: calendar) <= 30
        }
        guard let url else { return }
        // Only you may read or change it: folder 0700, file 0600 (set after every write, since an
        // atomic write makes a new file).
        try? FileManager.default.createDirectory(
            at: url.deletingLastPathComponent(), withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700])
        if let data = try? JSONEncoder().encode(keys.sorted()) {
            try? data.write(to: url, options: .atomic)
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        }
    }
}

// MARK: quick add

struct QuickEntry: Equatable, Sendable {
    var title: String
    var url: String
    var due: Day?
    var note: String
}

enum QuickAddError: Error, Equatable, LocalizedError {
    case empty, badDate(String), tooLong(String)

    var errorDescription: String? {
        switch self {
        case .empty: return "Type a title or paste a link."
        case .badDate(let s): return "Not a date I can read: \(s). Try 2027-01-31 or Jan 31."
        case .tooLong(let what): return "The \(what) is too long."
        }
    }
}

/// What the server accepts (src/atelier/server.py LIMITS).
let titleLimit = 300, urlLimit = 2000, noteLimit = 5000, manualLimit = 500

private func webURL(_ token: String) -> URL? {
    guard let u = URL(string: token), let scheme = u.scheme?.lowercased(),
          scheme == "http" || scheme == "https", let host = u.host, !host.isEmpty else {
        return nil
    }
    return u
}

/// "Summer Research Program (example.edu)" from a bare link, so a pasted URL still gets a
/// readable name (the app cannot fetch the page: it only talks to localhost).
func titleFromLink(_ url: URL) -> String {
    let host = (url.host ?? "").replacingOccurrences(of: "www.", with: "")
    let last = url.pathComponents.last(where: { $0 != "/" && !$0.isEmpty }) ?? ""
    let stem = (last as NSString).deletingPathExtension
        .replacingOccurrences(of: "-", with: " ").replacingOccurrences(of: "_", with: " ")
        .trimmingCharacters(in: .whitespaces)
    guard stem.count >= 3, stem.rangeOfCharacter(from: .letters) != nil else { return host }
    return stem.prefix(1).uppercased() + stem.dropFirst() + " (" + host + ")"
}

/// A typed date: 2027-01-31, 1/31, 1/31/27, 1/31/2027, "Jan 31", "January 31, 2027", "31 Jan",
/// today, tomorrow. With no year it is the next such day (this year, or next if it has passed).
func parseUserDay(_ text: String, today: Day, calendar: Calendar = .current) -> Day? {
    let s = text.trimmingCharacters(in: .whitespaces).lowercased()
        .replacingOccurrences(of: ",", with: " ")
        .split(separator: " ").joined(separator: " ")
    if s == "today" { return today }
    if s == "tomorrow" { return today.adding(days: 1, calendar: calendar) }
    if let d = Day(iso: s, calendar: calendar), s.count == 10 { return d }
    let months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    func month(_ w: Substring) -> Int? {
        w.count >= 3 ? months.firstIndex(of: String(w.prefix(3))).map { $0 + 1 } : nil
    }
    func year(_ w: Substring) -> Int? {
        guard let y = Int(w) else { return nil }
        return w.count == 2 ? 2000 + y : (w.count == 4 ? y : nil)
    }
    var m: Int?, d: Int?, y: Int?
    let slash = s.split(separator: "/", omittingEmptySubsequences: false)
    let words = s.split(separator: " ")
    if slash.count == 2 || slash.count == 3 {
        m = Int(slash[0]); d = Int(slash[1]); y = slash.count == 3 ? year(slash[2]) : nil
        if slash.count == 3 && y == nil { return nil }
    } else if words.count == 2 || words.count == 3 {
        if let mm = month(words[0]), let dd = Int(words[1]) { m = mm; d = dd }
        else if let dd = Int(words[0]), let mm = month(words[1]) { m = mm; d = dd }
        if words.count == 3 { y = year(words[2]); if y == nil { return nil } }
    }
    guard let m, let d else { return nil }
    if let y { return Day(checked: y, m, d, calendar: calendar) }
    guard let this = Day(checked: today.year, m, d, calendar: calendar) else { return nil }
    return this < today ? Day(checked: today.year + 1, m, d, calendar: calendar) : this
}

/// The panel's three fields as an entry. The first holds a link, a title, or both ("Summer REU
/// https://..."); a link alone is named from its address.
func parseQuickAdd(first: String, date: String, note: String, today: Day,
                   calendar: Calendar = .current) -> Result<QuickEntry, QuickAddError> {
    let tokens = first.split(whereSeparator: \.isWhitespace).map(String.init)
    let link = tokens.first(where: { webURL($0) != nil })
    let words = tokens.filter { $0 != link }.joined(separator: " ")
    var title = words
    if title.isEmpty, let link, let u = webURL(link) { title = titleFromLink(u) }
    if title.isEmpty { return .failure(.empty) }
    if title.count > titleLimit { return .failure(.tooLong("title")) }
    if (link ?? "").count > urlLimit { return .failure(.tooLong("link")) }
    let cleanNote = note.trimmingCharacters(in: .whitespacesAndNewlines)
    if cleanNote.count > noteLimit { return .failure(.tooLong("note")) }
    var due: Day?
    let typed = date.trimmingCharacters(in: .whitespaces)
    if !typed.isEmpty {
        guard let d = parseUserDay(typed, today: today, calendar: calendar) else {
            return .failure(.badDate(typed))
        }
        due = d
    }
    return .success(QuickEntry(title: title, url: link ?? "", due: due, note: cleanNote))
}

func isoStamp(_ date: Date) -> String {
    let f = ISO8601DateFormatter()
    f.formatOptions = [.withInternetDateTime]
    return f.string(from: date)
}

/// A fresh entry id the way the page makes them ("manual:" + base-36 time + random).
func newEntryID(now: Date, random: Int = Int.random(in: 0..<(36 * 36 * 36 * 36 * 36 * 36))) -> String {
    "manual:" + String(Int(now.timeIntervalSince1970 * 1000), radix: 36)
        + String(random, radix: 36)
}

enum SaveError: Error, Equatable, LocalizedError {
    case tooMany, unreadable
    var errorDescription: String? {
        switch self {
        case .tooMany: return "There are already \(manualLimit) entries of your own."
        case .unreadable: return "The saved state could not be read."
        }
    }
}

/// The saved state (v2) with the entry added to "manual" and starred in "items" (so it sits in
/// To do), keeping everything else in it as it was. `state` is nil when nothing was saved yet.
func addingEntry(_ entry: QuickEntry, id: String, now: Date,
                 to state: [String: Any]?) throws -> [String: Any] {
    var root = state ?? ["version": 2, "items": [String: Any](), "manual": [Any]()]
    guard var manual = root["manual"] as? [Any] ?? (root["manual"] == nil ? [] : nil),
          var items = root["items"] as? [String: Any] ?? (root["items"] == nil ? [:] : nil)
    else { throw SaveError.unreadable }
    if manual.count >= manualLimit { throw SaveError.tooMany }
    let stamp = isoStamp(now)
    manual.append(["id": id, "title": entry.title, "kind": "other", "url": entry.url,
                   "added": stamp] as [String: Any])
    var record: [String: Any] = ["star": true, "star_at": stamp]
    if !entry.note.isEmpty { record["note"] = entry.note }
    if let due = entry.due { record["due"] = due.iso }
    items[id] = record
    root["manual"] = manual
    root["items"] = items
    root["version"] = 2
    return root
}
