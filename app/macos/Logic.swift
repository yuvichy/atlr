// atlr's testable logic, Foundation only (no AppKit): when to say what the server says is due (which
// is decided in src/atelier/reminders.py), the log that keeps it from being said twice, and how a
// quick-add entry becomes a change to the saved tracking state. The tests are in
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

// MARK: what the server says to announce

/// One date of a thing: the program's, one of its rounds, or the one you set.
struct Due: Sendable, Equatable {
    var day: Day
    /// The exact moment, when it is stated.
    var at: Date? = nil
    /// What stands under the name: the page it is on, and whether the date is your own.
    var section = ""

    func end(_ calendar: Calendar = .current) -> Date {
        at ?? day.adding(days: 1, calendar: calendar).date(calendar: calendar)
    }
}

/// One thing of yours, as GET /api/reminders gives it (src/atelier/reminders.py says what is yours and
/// which dates it has), with every date that is coming, soonest first, and those of the last days.
struct Reminder: Sendable, Equatable {
    var id: String
    var title: String
    var dates: [Due]
    /// The page's address of it, after "#".
    var open = ""
    /// Ids it was announced under before: a new id never repeats a notice.
    var was: [String] = []
    /// You typed it in yourself.
    var added = false
}

/// A program that closes this week and is not yours: only ever part of the one summary.
struct Closing: Sendable, Equatable {
    var key: String
    var title: String
}

enum Frequency: String, Sendable { case off, daily, weekly }

struct Announcements: Sendable, Equatable {
    var own: [Reminder] = []
    var closing: [Closing] = []
    var summary = Frequency.daily
    /// Whether atlr starts with the Mac (Settings › Reminders).
    var login = true
    /// Which of your files could not be read, in the server's words; "" when all is well.
    var notice = ""
}

/// nil for anything but the server's answer: then what was planned stays as it is.
func parseAnnouncements(_ data: Data, calendar: Calendar = .current) -> Announcements? {
    guard let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          let own = root["own"] as? [[String: Any]],
          let closing = root["closing"] as? [[String: Any]] else { return nil }
    func due(_ raw: [String: Any]) -> Due? {
        (raw["day"] as? String).flatMap { Day(iso: $0, calendar: calendar) }.map {
            Due(day: $0, at: (raw["at"] as? String).flatMap(instant), section: raw["section"] as? String ?? "")
        }
    }
    return Announcements(
        own: own.compactMap { raw in
            let dates = (raw["dates"] as? [[String: Any]] ?? []).compactMap(due)
            guard let id = raw["id"] as? String, let title = raw["title"] as? String, !dates.isEmpty
            else { return nil }
            return Reminder(id: id, title: title, dates: dates, open: raw["open"] as? String ?? "",
                            was: raw["was"] as? [String] ?? [], added: raw["added"] as? Bool ?? false)
        },
        closing: closing.compactMap { raw in
            guard let id = raw["id"] as? String, let title = raw["title"] as? String, let when = due(raw)
            else { return nil }
            return Closing(key: "\(id)|\(when.day.iso)", title: title)
        },
        summary: (root["summary"] as? String).flatMap(Frequency.init) ?? .daily,
        login: root["login"] as? Bool ?? true, notice: root["notice"] as? String ?? "")
}

/// "2027-01-10T23:59:00-12:00" as a moment.
func instant(_ text: String) -> Date? {
    let f = ISO8601DateFormatter()
    if let date = f.date(from: text) { return date }
    f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    return f.date(from: text)
}

// MARK: when to say it

/// Announced 7 days before, 2 days before and on the last morning, at 9:00.
let leadDays = [7, 2, 0]
let notifyHour = 9
/// The time that the last reminder leaves at least. A deadline at 8:00 (or in the night, as one in
/// another zone often is here) has its last morning the day before.
let timeToAct: TimeInterval = 3 * 3600
/// What is due within this time when atlr first hears of it is said at once; another step that was
/// missed waits for 9:00.
let urgent: TimeInterval = 24 * 3600
/// Nothing is said from 22:00 to 8:00, but for what you added yourself and is due within 12 hours, and
/// what was missed and is over before the morning (not within an hour of your marking it: you know).
let quietFrom = 22, quietUntil = 8
let tonight: TimeInterval = 12 * 3600
let justNow: TimeInterval = 3600
/// How far ahead macOS is given the notices, so that they come while the app is closed. It keeps 64.
let daysAhead = 30
let mostGiven = 60
/// More than this at one moment are one summary, so that nothing can flood.
let atMost = 3

func isQuiet(_ now: Date, calendar: Calendar = .current) -> Bool {
    let hour = calendar.component(.hour, from: now)
    return hour >= quietFrom || hour < quietUntil
}

/// The next 9:00 after `now`; 8:00 of that day when 9:00 would leave less than three hours; nil when it
/// is over by then.
func nextMorning(_ now: Date, end: Date, calendar: Calendar = .current) -> Date? {
    var day = Day(now, calendar: calendar)
    if day.date(hour: notifyHour, calendar: calendar) <= now { day = day.adding(days: 1, calendar: calendar) }
    let nine = day.date(hour: notifyHour, calendar: calendar)
    if end.timeIntervalSince(nine) >= timeToAct { return nine }
    let eight = day.date(hour: quietUntil, calendar: calendar)
    return eight > now && eight < end ? eight : nil
}

/// When the running app first heard of each date: what is new while it listens is what you just marked.
struct Heard: Sendable {
    private var since: [String: Date] = [:]
    private var answered: Date?

    static func key(_ r: Reminder, _ due: Due) -> String { "\(r.id)|\(due.day.iso)" }

    /// Takes an answer of the server; gives the dates that you marked within the last hour.
    mutating func news(_ own: [Reminder], now: Date) -> Set<String> {
        let listening = answered.map { now.timeIntervalSince($0) < justNow } ?? false
        var next: [String: Date] = [:]
        for r in own {
            for due in r.dates {
                next[Self.key(r, due)] = since[Self.key(r, due)] ?? (listening ? now : .distantPast)
            }
        }
        since = next
        answered = now
        return Set(next.filter { now.timeIntervalSince($0.value) < justNow }.keys)
    }
}

/// The day whose 9:00 is the last reminder.
func lastMorning(_ due: Due, calendar: Calendar = .current) -> Day {
    guard let at = due.at else { return due.day }
    let latest = at.addingTimeInterval(-timeToAct)
    let day = Day(latest, calendar: calendar)
    return day.date(hour: notifyHour, calendar: calendar) <= latest
        ? day : day.adding(days: -1, calendar: calendar)
}

struct Notice: Codable, Equatable, Sendable {
    var key: String
    var title: String
    var subtitle: String
    var body: String
    /// What a click opens: the page's address after "#".
    var open: String
    /// When it is said.
    var at: Date
    /// The steps that saying it settles: its own, and earlier ones that were not said.
    var settles: [String]
    /// When what it speaks of is over; nil when it speaks of no date.
    var end: Date? = nil
}

/// The notices of one reminder from `now` on. Its dates follow each other: the steps of a later one
/// begin when the one before is over, or on its own last morning when that is before (a deadline in the
/// night after a date of yours). `promised`: when a step that is not said yet was to be said.
/// `news`: what you marked within the last hour. `skipped`: steps with nothing left to say, as a later one
/// was said.
func steps(_ r: Reminder, handled: Set<String>, promised: [String: Date], news: Set<String> = [], now: Date,
           calendar: Calendar = .current) -> (notices: [Notice], skipped: [String]) {
    var out: [Notice] = [], skipped: [String] = []
    var from = now
    for due in r.dates {
        let last = lastMorning(due, calendar: calendar).date(hour: notifyHour, calendar: calendar)
        from = max(now, min(from, last.addingTimeInterval(-1)))
        let found = steps(r, due, from: from, handled: handled, promised: promised,
                          isNews: news.contains(Heard.key(r, due)), now: now, calendar: calendar)
        out += found.notices
        skipped += found.skipped
        from = max(from, due.end(calendar))
    }
    return (out, skipped)
}

/// The same for one date, from the moment `from` on: `now`, or the end of the date before it. Of the
/// steps that are over by then only the most urgent is still said: at once on its own day, when the
/// deadline is within 24 hours, or when its promised moment has come; else at the next 9:00.
private func steps(_ r: Reminder, _ due: Due, from: Date, handled: Set<String>, promised: [String: Date],
                   isNews: Bool, now: Date, calendar: Calendar) -> (notices: [Notice], skipped: [String]) {
    let end = due.end(calendar), last = lastMorning(due, calendar: calendar)
    func key(_ step: String, _ id: String? = nil) -> String { "\(id ?? r.id)|\(due.day.iso)|\(step)" }
    func said(_ step: String) -> Bool {
        handled.contains(key(step)) || r.was.contains { handled.contains(key(step, $0)) }
    }
    func time(_ lead: Int) -> Date {
        last.adding(days: -lead, calendar: calendar).date(hour: notifyHour, calendar: calendar)
    }
    func notice(_ step: String, at moment: Date, _ settles: [String]) -> Notice {
        Notice(key: key(step), title: r.title, subtitle: due.section,
               body: whenText(due, today: Day(moment, calendar: calendar), calendar: calendar),
               open: r.open, at: moment, settles: settles, end: end)
    }
    /// The first moment from now on: not in the night, but for what you added and is due before noon, and
    /// what no morning is left for.
    func allowed(_ end: Date) -> Date? {
        let mine = r.added && end.timeIntervalSince(now) <= tonight
        if mine || !isQuiet(now, calendar: calendar) { return now }
        return nextMorning(now, end: end, calendar: calendar) ?? (isNews ? nil : now)
    }

    if end <= now {
        // Over, and its last reminder was given to macOS while nobody saw whether it came: the Mac was off.
        guard let was = promised[key("0")], !said("0"), !said("late") else { return ([], []) }
        let moment = was > now ? was : allowed(.distantFuture)
        return (moment.map { [notice("late", at: $0, [key("late")] + leadDays.map { key("\($0)") })] } ?? [], [])
    }
    let over = leadDays.filter { time($0) <= from }
    var ahead = leadDays.filter { time($0) > from && !said("\($0)") }
    var left = over.filter { !said("\($0)") }.map { key("\($0)") }
    var out: [Notice] = [], skipped: [String] = []
    if let latest = over.last, !left.isEmpty {
        let morning = promised[key("\(latest)")]
        let atOnce = from == now && (Day(time(latest), calendar: calendar) == Day(now, calendar: calendar)
            || morning.map { $0 <= now } ?? (end.timeIntervalSince(now) <= urgent))
        let moment = atOnce ? allowed(end)
            : from == now ? morning ?? nextMorning(now, end: end, calendar: calendar)
            : nextMorning(from, end: end, calendar: calendar)
        if said("\(latest)") {
            skipped = left
            left = []
        } else if let moment, ahead.first.map({ time($0) > moment }) ?? true {
            // once a day is enough, and once is enough for what you typed in for tonight
            let quiet = moment == now && isQuiet(now, calendar: calendar)
            while let next = ahead.first,
                  quiet || Day(time(next), calendar: calendar) == Day(moment, calendar: calendar) {
                left.append(key("\(next)"))
                ahead.removeFirst()
            }
            out.append(notice("\(latest)", at: moment, left))
            left = []
        }  // else the next step comes by then and says it
    }
    for lead in ahead where time(lead) <= now.addingTimeInterval(Double(daysAhead) * 86400) {
        out.append(notice("\(lead)", at: time(lead), left + [key("\(lead)")]))
        left = []
    }
    return (out, skipped)
}

/// "A, B, C and 4 more". Names go without what stands in brackets or after a comma, so that the
/// commas are those of the list.
func listed(_ names: [String]) -> String {
    func short(_ full: String) -> String {
        let head = full.components(separatedBy: " (")[0].components(separatedBy: ", ")[0]
        let name = head.count < 8 ? full : head
        if name.count <= 48 { return name }
        let cut = name.prefix(48)
        return (cut.lastIndex(of: " ").map { cut[..<$0] } ?? cut)
            .trimmingCharacters(in: CharacterSet(charactersIn: " ,:;(-")) + "…"
    }
    let shown = names.prefix(atMost).map(short)
    let more = names.count - shown.count
    if more > 0 { return shown.joined(separator: ", ") + " and \(more) more" }
    return shown.count < 2 ? shown.joined()
        : shown.dropLast().joined(separator: ", ") + " and " + shown.last!
}

/// `notices` (soonest deadline first) with never more than `atMost` at one moment: the rest of them
/// are one. What is over by then comes after what is not. In order of time.
func batched(_ notices: [Notice]) -> [Notice] {
    Dictionary(grouping: notices, by: \.at).sorted { $0.key < $1.key }.flatMap { moment, all in
        if all.count <= atMost { return all }
        func isOver(_ n: Notice) -> Bool { n.end.map { $0 <= moment } ?? false }
        let sorted = all.filter { !isOver($0) } + all.filter(isOver)
        let rest = sorted.dropFirst(atMost), over = rest.filter(isOver).count, open = rest.count - over
        let title = over == 0 ? "\(open) more due soon" : open == 0 ? "\(over) more were due"
            : "\(open) more due soon, \(over) \(over == 1 ? "was" : "were") due"
        return sorted.prefix(atMost) + [Notice(
            key: "rest|\(isoStamp(moment))", title: title, subtitle: "",
            body: listed(rest.map(\.title)), open: "todo", at: moment,
            settles: rest.flatMap(\.settles), end: rest.first?.end)]
    }
}

/// "Due in 2 days, Sun Jan 10, 10:00 PM". The date always stands there: macOS says a notice late when
/// the Mac was asleep at 9:00, and then only the date is still right.
func whenText(_ due: Due, today: Day, calendar: Calendar = .current) -> String {
    let f = DateFormatter()
    f.calendar = calendar
    f.timeZone = calendar.timeZone
    f.locale = Locale(identifier: "en_US_POSIX")
    f.dateFormat = "h:mm a"
    let time = due.at.map { ", " + f.string(from: $0) } ?? ""
    let day = due.at.map { Day($0, calendar: calendar) } ?? due.day
    f.dateFormat = "EEE MMM d"
    let date = f.string(from: day.date(hour: 12, calendar: calendar)) + time
    switch today.days(to: day, calendar: calendar) {
    case ..<(-1): return "Was due \(date)"
    case -1: return "Was due yesterday, \(date)"
    case 0: return "Due today, \(date)"
    case 1: return "Due tomorrow, \(date)"
    case let left: return "Due in \(left) days, \(date)"
    }
}

// MARK: what macOS is to do

/// A notice that waits for its moment: macOS has it (`given`), or would not take it.
struct Planned: Codable, Equatable, Sendable {
    var notice: Notice
    var given: Bool
}

struct Plan: Equatable, Sendable {
    /// To be said now.
    var post: [Notice] = []
    /// To be given to macOS for later.
    var schedule: [Notice] = []
    /// What macOS has and is to forget: said by now, changed, or finished.
    var cancel: Set<String> = []
    /// Steps that are settled without a notice.
    var settled: Set<String> = []
    /// What waits already and stays.
    var waiting: [String: Planned] = [:]
}

/// How often the server is asked, and how often the app looks whether there is a reason to ask now.
let checkInterval: TimeInterval = 15 * 60
let lookInterval: TimeInterval = 60

/// Whether to ask the server now: it is time, a notice is about to come (so that nothing finished is
/// announced) or its moment is over, or the server did not answer the last time.
func shouldAsk(_ log: NoticeLog, checkedAt: Date, now: Date) -> Bool {
    let ago = now.timeIntervalSince(checkedAt)
    let next = log.planned.values.map { $0.notice.at.timeIntervalSince(now) }.min() ?? .infinity
    return next <= 0 || (next <= 1.5 * lookInterval && ago > 45) || log.silentSince != nil || ago >= checkInterval
}

/// How long macOS may take to say what it was given, and how far apart two looks of a running app are at most.
let grace: TimeInterval = 300

/// What became of the notices whose moment has come. One was said when it stands in Notification Center
/// (`delivered`), or when the app was running at that moment (`lastLook`: when it looked before) and
/// macOS has it no more (`pending`). Otherwise nobody knows: the Mac may have been off, and macOS forgets
/// what it missed. Then it counts as not said: once too often is better than never.
func reckoned(_ log: NoticeLog, pending: Set<String>, delivered: Set<String>, lastLook: Date?, now: Date,
              today: Day, calendar: Calendar = .current) -> NoticeLog {
    var log = log
    var said = delivered
    for (key, waits) in log.planned where waits.given && waits.notice.at <= now {
        let late = now.timeIntervalSince(waits.notice.at)
        let watched = lastLook.map { waits.notice.at.timeIntervalSince($0) <= grace } ?? false
        if delivered.contains(key) || (!pending.contains(key) && watched && late <= grace) {
            said.formUnion(waits.notice.settles)
            log.planned[key] = nil
        } else if !(pending.contains(key) && late <= grace) {
            log.planned[key]?.given = false
        }  // else it is about to come
    }
    if !said.isSubset(of: log.sent) { log.add(said, today: today, calendar: calendar) }
    return log
}

/// What to do at `now` so that every step of `own` is said once (`log` after `reckoned`). `pending`:
/// the keys that macOS still has; `news`: what you marked within the last hour (`Heard`).
func plan(_ own: [Reminder], log: NoticeLog, pending: Set<String>, news: Set<String> = [], now: Date,
          calendar: Calendar = .current) -> Plan {
    var plan = Plan()
    var handled = log.sent
    var promised: [String: Date] = [:]
    for (key, waits) in log.planned {
        if key.hasPrefix(testKey) {
            if waits.given { plan.waiting[key] = waits; continue }
            var missed = waits.notice
            missed.body = "macOS did not say this one (was the Mac off?), so atlr does."
            plan.post.append(missed)
        } else if waits.given && waits.notice.at <= now {  // it is about to come
            handled.formUnion(waits.notice.settles)
            plan.waiting[key] = waits
        } else {
            for step in waits.notice.settles { promised[step] = waits.notice.at }
        }
    }
    var notices: [Notice] = []
    for r in own {
        let found = steps(r, handled: handled, promised: promised, news: news, now: now, calendar: calendar)
        notices += found.notices
        plan.settled.formUnion(found.skipped)
    }
    for notice in batched(notices) {
        if notice.at <= now {
            plan.post.append(notice)
        } else if plan.waiting.count + plan.schedule.count >= mostGiven {
            break  // macOS keeps no more: the nearest come first, the others when these are said
        } else if let has = log.planned[notice.key], has.given, has.notice == notice,
                  pending.contains(notice.key) {
            plan.waiting[notice.key] = has
        } else {
            plan.schedule.append(notice)
        }
    }
    plan.cancel = pending.subtracting(plan.waiting.keys).subtracting(plan.schedule.map(\.key))
    return plan
}

// `--test-notices`: they go the way of every notice, but belong to no program.
let testKey = "test|"

func testPair(_ now: Date, calendar: Calendar = .current) -> (Notice, Notice) {
    let key = "\(testKey)\(Day(now, calendar: calendar).iso)|\(isoStamp(now))"
    func notice(_ n: Int, _ body: String, _ at: Date) -> Notice {
        Notice(key: "\(key)-\(n)", title: "Test \(n) of 2", subtitle: "", body: body, open: "todo",
               at: at, settles: ["\(key)-\(n)"])
    }
    return (notice(1, "Said at once. Now quit atlr: the second comes in two minutes.", now),
            notice(2, "macOS said this by itself. A click opens atlr on To do.", now.addingTimeInterval(120)))
}

/// Carries `plan` out and returns the log after it. Each step is saved the moment macOS took it, one by
/// one: a refused notice stays due for the next check, and nothing is ever said twice.
@MainActor
func carryOut(_ plan: Plan, log: NoticeLog, today: Day, calendar: Calendar = .current,
              post: (Notice) async -> Bool, schedule: (Notice) async -> Bool,
              cancel: (Set<String>) -> Void) async -> NoticeLog {
    var log = log
    if !plan.cancel.isEmpty { cancel(plan.cancel) }
    log.planned = plan.waiting
    log.add(plan.settled, today: today, calendar: calendar)
    for notice in plan.schedule {
        log.planned[notice.key] = Planned(notice: notice, given: await schedule(notice))
        log.save()
    }
    for notice in plan.post where await post(notice) {
        log.add(Set(notice.settles), today: today, calendar: calendar)
    }
    return log
}

/// The notices that the app has to say itself, when the server does not answer at their moment: macOS
/// would not take them, or lost them. At night only those that no morning is left for.
func overdue(_ log: NoticeLog, now: Date, calendar: Calendar = .current) -> [Notice] {
    func mayCome(_ n: Notice) -> Bool {
        guard isQuiet(now, calendar: calendar) else { return true }
        guard let end = n.end, end > now else { return false }
        return nextMorning(now, end: end, calendar: calendar) == nil
    }
    return batched(log.planned.values.map { ($0.given, $0.notice) }
        .filter { !$0.0 && $0.1.at <= now && mayCome($0.1) }.map(\.1)
        .sorted { ($0.at, $0.key) < ($1.at, $1.key) }.map { var n = $0; n.at = now; return n })
}

// MARK: the one summary

/// What is said of the programs that close this week and are not yours: once a day (or on Mondays), from
/// 9:00 on, and only when one is new since the last time. `notice` nil: nothing to say, but the day is
/// dealt with. nil: not the time. The first time ever waits for the next 9:00.
func summary(_ said: Announcements, log: NoticeLog, now: Date,
             calendar: Calendar = .current) -> (notice: Notice?, day: Day)? {
    let today = Day(now, calendar: calendar)
    let weekday = calendar.component(.weekday, from: now)  // 1 is Sunday
    let day = said.summary == .weekly ? today.adding(days: -((weekday + 5) % 7), calendar: calendar) : today
    let isTime = now >= day.date(hour: notifyHour, calendar: calendar)
    if said.summary == .off { return nil }
    guard let last = log.summaryDay else { return (nil, isTime ? day : day.adding(days: -1, calendar: calendar)) }
    if !isTime || isQuiet(now, calendar: calendar) || last >= day { return nil }
    let fresh = said.closing.filter { !log.summarised.contains($0.key) }
    if fresh.isEmpty { return (nil, day) }
    let names = (fresh + said.closing.filter { log.summarised.contains($0.key) }).map(\.title)
    return (Notice(key: "closing|\(day.iso)", title: "", subtitle: "",
                   body: "Closing this week, not on your list: " + listed(names),
                   open: "deadlines", at: now, settles: []), day)
}

// MARK: a server that says nothing

/// Why the app does not know what is due.
enum Silence: String, Error, Codable, Sendable {
    /// Nothing answers.
    case down
    /// Something answers, but it does not know GET /api/reminders: it was started before an update.
    case old

    /// What the menu says.
    var words: String {
        switch self {
        case .down: return "atlr’s server does not answer: new deadlines are not known"
        case .old: return "atlr’s server is older than this app: restart it, or deadlines are not known"
        }
    }
}

/// Said once when the server was silent for a day, not at night, and only after some `tries` in a row:
/// when the Mac was off meanwhile, its server may just be starting.
func silenceNotice(_ log: NoticeLog, _ why: Silence, tries: Int, now: Date,
                   calendar: Calendar = .current) -> Notice? {
    guard let since = log.silentSince, !log.silenceSaid, now.timeIntervalSince(since) >= 86400, tries >= 5,
          !isQuiet(now, calendar: calendar) else { return nil }
    let last = log.planned.values.filter(\.given).map(\.notice.at).max()
    let f = DateFormatter()
    f.calendar = calendar
    f.timeZone = calendar.timeZone
    f.locale = Locale(identifier: "en_US_POSIX")
    f.dateFormat = "EEE MMM d"
    let known = last.map { "Deadlines it knew by then still come, up to \(f.string(from: $0)); new ones do not." }
        ?? "Nothing is announced."
    return Notice(key: "silence|\(Day(since, calendar: calendar).iso)", title: "",  subtitle: "",
                  body: (why == .old ? "atlr’s server is older than the app: restart it. " : "atlr’s server has not answered since \(f.string(from: since)). ")
                      + known, open: "status", at: now, settles: [])
}

/// The address a notification opens: the site's, with `fragment` ("item=<id>", "todo") as the server
/// wrote it.
func pageURL(_ fragment: String, base: URL) -> URL? {
    guard var parts = URLComponents(url: base, resolvingAgainstBaseURL: false),
          URL(string: "#" + fragment) != nil else { return nil }
    parts.percentEncodedFragment = fragment
    return parts.url
}

// MARK: whether macOS lets it through

enum Permission: String, Sendable {
    case granted, denied
    /// The question was not asked yet, or asked and not answered.
    case unasked, unanswered

    /// What the menu says while nothing gets through.
    var words: String? {
        switch self {
        case .granted, .unasked: return nil
        case .denied: return "Notifications are off: no deadline is announced"
        case .unanswered: return "Notifications wait for your permission: no deadline is announced"
        }
    }
}

// MARK: one copy

/// A running copy of atlr.
struct Copy: Equatable, Sendable {
    var path: String
    var started: Date
    var pid: Int32
}

/// Two copies would say everything twice, so one stays: the installed one, as another may be an old
/// build; of equal ones the first.
func copyThatStays(_ copies: [Copy], home: String = NSHomeDirectory()) -> Copy? {
    copies.min {
        let a = isInstalled($0.path, home: home), b = isInstalled($1.path, home: home)
        return a != b ? a : ($0.started, $0.pid) < ($1.started, $1.pid)
    }
}

func isInstalled(_ app: String, home: String) -> Bool {
    app.hasPrefix(home + "/Applications/") || app.hasPrefix("/Applications/")
}

// MARK: starting with the Mac

let loginLabel = "com.atelier.app"

/// The job that opens atlr in the menu bar when you log in, as atlr's server and refresh have theirs
/// (src/atelier/install.py; `atlr uninstall` removes this one too).
func loginJob(app: String) -> [String: Any] {
    ["Label": loginLabel, "RunAtLoad": true, "LimitLoadToSessionType": "Aqua",
     "ProgramArguments": ["/usr/bin/open", "-g", "-a", app, "--args", "--background"]]
}

/// Writes the job into `folder` (~/Library/LaunchAgents), or removes it; only a file of ours is ever
/// touched, and none for a copy of atlr that is not installed. launchd reads it at the next login.
/// Whether the folder is now as it should be.
func setLogin(_ on: Bool, app: String, folder: URL, home: String = NSHomeDirectory()) -> Bool {
    let file = folder.appendingPathComponent("\(loginLabel).plist")
    let old = (try? Data(contentsOf: file)).flatMap {
        try? PropertyListSerialization.propertyList(from: $0, format: nil) as? [String: Any]
    }
    if FileManager.default.fileExists(atPath: file.path), old?["Label"] as? String != loginLabel { return false }
    if !on {
        return old == nil || (try? FileManager.default.removeItem(at: file)) != nil
    }
    guard isInstalled(app, home: home) else { return false }
    let job = loginJob(app: app)
    if let old, NSDictionary(dictionary: old).isEqual(to: job) { return true }
    guard let data = try? PropertyListSerialization.data(fromPropertyList: job, format: .xml, options: 0)
    else { return false }
    try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
    return (try? data.write(to: file, options: .atomic)) != nil
}

// MARK: the log

/// What was said and what waits, kept in a JSON file so a restart never repeats a notice. Steps of days
/// more than 30 days past are dropped when one is added.
struct NoticeLog: Sendable {
    private(set) var sent: Set<String> = []
    var planned: [String: Planned] = [:]
    /// The day (weekly: the Monday) the last summary was for, and the programs it knew.
    var summaryDay: Day?
    var summarised: Set<String> = []
    /// Since when the server says nothing, and whether that was said.
    var silentSince: Date?
    var silenceSaid = false
    let url: URL?

    private struct File: Codable {
        var sent: [String]
        var planned: [String: Planned]
        var summaryDay: String?
        var summarised: [String]
        var silentSince: Date?
        var silenceSaid: Bool?
    }

    init(url: URL?, calendar: Calendar = .current) {
        self.url = url
        guard let url, let data = try? Data(contentsOf: url) else { return }
        if let file = try? JSONDecoder().decode(File.self, from: data) {
            sent = Set(file.sent)
            planned = file.planned
            summaryDay = file.summaryDay.flatMap { Day(iso: $0, calendar: calendar) }
            summarised = Set(file.summarised)
            silentSince = file.silentSince
            silenceSaid = file.silenceSaid ?? false
        } else if let old = try? JSONDecoder().decode([String].self, from: data) {
            sent = Set(old)  // as it was before notices were planned ahead
        }
    }

    mutating func add(_ steps: Set<String>, today: Day, calendar: Calendar = .current) {
        sent.formUnion(steps)
        sent = sent.filter { isRecent($0, today, calendar) }
        summarised = summarised.filter { isRecent($0, today, calendar) }
        save()
    }

    private func isRecent(_ key: String, _ today: Day, _ calendar: Calendar) -> Bool {
        let parts = key.split(separator: "|")
        guard parts.count > 1, let day = Day(iso: String(parts[1]), calendar: calendar) else { return true }
        return day.days(to: today, calendar: calendar) <= 30
    }

    func save() {
        guard let url else { return }
        // Only you may read or change it: folder 0700, file 0600 (set after every write, since an
        // atomic write makes a new file).
        try? FileManager.default.createDirectory(
            at: url.deletingLastPathComponent(), withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700])
        let file = File(sent: sent.sorted(), planned: planned, summaryDay: summaryDay?.iso,
                        summarised: summarised.sorted(), silentSince: silentSince, silenceSaid: silenceSaid)
        if let data = try? JSONEncoder().encode(file) {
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
