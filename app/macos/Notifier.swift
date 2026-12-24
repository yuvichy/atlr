// Notifications: while atlr runs (its window may be closed, it stays in the menu bar) it asks the
// local server every 15 minutes, right before it speaks, after every wake and whenever the page saves a
// mark, what is due, and gives macOS the notices of the next 30 days, so that they come at 9:00 also
// while the app is closed. What was said is remembered in a file, so nothing is said twice. Clicking a
// notification opens atlr on that item. The rules are in Logic.swift; what is due is decided in
// src/atelier/reminders.py.

import AppKit
@preconcurrency import UserNotifications

@MainActor
final class DeadlineNotifier: NSObject, UNUserNotificationCenterDelegate {
    private let api: SiteAPI
    private var log: NoticeLog
    private var checking = false
    private var again = false
    private var checkedAt = Date.distantPast
    private var lastLook: Date?
    private var heard = Heard()
    private var permission: Permission?
    private var told: Permission?
    private var asking = false
    private var tries = 0  // how often in a row the server did not answer
    private var timer: Timer?
    private var awake: (any NSObjectProtocol)?
    /// Called with the page's address of an item when its notification is clicked.
    var onOpen: (String) -> Void = { _ in }
    /// Called with whether macOS lets notifications through, when that changed.
    var onPermission: (Permission) -> Void = { _ in }
    /// Called with what the server says of files it could not read ("" when all is well).
    var onNotice: (String) -> Void = { _ in }
    /// Called with why the server says nothing, or nil when it answered.
    var onSilence: (Silence?) -> Void = { _ in }

    init(api: SiteAPI) {
        self.api = api
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        log = NoticeLog(url: support.appendingPathComponent("atlr/notified.json"))
        super.init()
    }

    func start() {
        UNUserNotificationCenter.current().delegate = self
        // macOS slows the timers of an app without a window down to many minutes
        awake = ProcessInfo.processInfo.beginActivity(
            options: .userInitiatedAllowingIdleSystemSleep, reason: "deadlines are announced on time")
        timer = Timer.scheduledTimer(withTimeInterval: lookInterval, repeats: true) { [weak self] _ in
            Task { @MainActor in await self?.look() }
        }
        timer?.tolerance = 10
        NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification, object: nil, queue: .main
        ) { [weak self] _ in Task { @MainActor in await self?.checkSoon(after: 20) } }
        // a clicked notification may have started the app: it is heard first
        Task {
            if CommandLine.arguments.contains("--test-notices") { await test() }
            await checkSoon(after: 3)
        }
    }

    /// `--test-notices` shows that macOS says both kinds: one at once, one that it is given for two
    /// minutes later, so that atlr can be quit before (docs/architecture.md, "On a real Mac").
    private func test() async {
        guard await allowed() == .granted else { return ask() }
        let (first, second) = testPair(Date())
        if await give(first, trigger: nil) { log.add(Set(first.settles), today: Day(Date())) }
        log.planned[second.key] = Planned(notice: second, given: await schedule(second))
        log.save()
    }

    /// The server, the network and what macOS says late need a moment after a wake.
    private func checkSoon(after seconds: UInt64) async {
        try? await Task.sleep(nanoseconds: seconds * 1_000_000_000)
        await check()
    }

    /// Every minute: is there a reason to ask now (`shouldAsk`, or a change in System Settings).
    private func look() async {
        let now = Date()
        if let before = lastLook, now.timeIntervalSince(before) > 3 * lookInterval {
            return await checkSoon(after: 20)  // the Mac was asleep: macOS first says what it held back
        }
        var ask = shouldAsk(log, checkedAt: checkedAt, now: now)
        if !ask { ask = await allowed() != permission }
        if ask { await check() } else { lastLook = now }
    }

    /// One pass; one more follows when something changed meanwhile.
    func check() async {
        if checking { again = true; return }
        checking = true
        defer { checking = false }
        repeat {
            again = false
            await pass()
            lastLook = Date()
        } while again
    }

    private func pass() async {
        checkedAt = Date()
        await tell(allowed())
        let center = UNUserNotificationCenter.current()
        let mayTalk = permission == .granted
        var pending: Set<String> = []
        if mayTalk {
            pending = Set(await center.pendingNotificationRequests().map(\.identifier))
            let delivered = Set(await center.deliveredNotifications().map(\.request.identifier))
            let now = Date()
            log = reckoned(log, pending: pending, delivered: delivered, lastLook: lastLook, now: now, today: Day(now))
        } else if !log.planned.isEmpty {  // nothing of it was or will be said
            center.removeAllPendingNotificationRequests()
            log.planned = [:]
            log.save()
        }
        let said: Announcements
        switch await api.announcements() {
        case .success(let answer): said = answer
        case .failure(let why): return await silent(why, mayTalk)
        }
        tries = 0
        onSilence(nil)
        onNotice(said.notice)
        _ = setLogin(said.login, app: Bundle.main.bundlePath, folder: agents)
        log.silentSince = nil
        log.silenceSaid = false
        guard mayTalk else {
            log.save()
            if permission == .unasked, !(said.own.isEmpty && said.closing.isEmpty) { ask() }
            return
        }
        let now = Date()
        log = await carryOut(
            plan(said.own, log: log, pending: pending, news: heard.news(said.own, now: now), now: now),
            log: log, today: Day(now),
            post: { await self.give($0, trigger: nil) },
            schedule: { await self.schedule($0) },
            cancel: { center.removePendingNotificationRequests(withIdentifiers: Array($0)) })
        if let step = summary(said, log: log, now: now) {
            if let notice = step.notice, await !give(notice, trigger: nil) { return }
            log.summaryDay = step.day
            if step.notice != nil { log.summarised.formUnion(said.closing.map(\.key)) }
            log.save()
        }
    }

    private var agents: URL {
        FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/LaunchAgents")
    }

    /// The server says nothing: the menu says so at the second try, a notice after a day. What macOS has
    /// comes anyway; what it would not take is said from the log.
    private func silent(_ why: Silence, _ mayTalk: Bool) async {
        let now = Date()
        tries += 1
        if tries > 1 { onSilence(why) }
        if log.silentSince == nil { log.silentSince = now }
        log.save()
        guard mayTalk else { return }
        for notice in overdue(log, now: now) where await give(notice, trigger: nil) {
            let done = Set(notice.settles)
            log.planned = log.planned.filter { done.isDisjoint(with: $0.value.notice.settles) }
            log.add(done, today: Day(now))
        }
        if let notice = silenceNotice(log, why, tries: tries, now: now), await give(notice, trigger: nil) {
            log.silenceSaid = true
            log.save()
        }
    }

    private func allowed() async -> Permission {
        switch await UNUserNotificationCenter.current().notificationSettings().authorizationStatus {
        case .denied: return .denied
        case .notDetermined: return asking || permission == .unanswered ? .unanswered : .unasked
        default: return .granted
        }
    }

    /// Keeps the menu and the page right.
    private func tell(_ now: Permission) async {
        if now != permission { onPermission(now) }
        permission = now
        if now != .unasked, now != told, await api.tell(now) { told = now }
    }

    /// macOS's question comes the first time there is something to say. Nothing waits for the answer:
    /// it may stand there for days, and you may give it in System Settings instead.
    private func ask() {
        if asking { return }
        asking = true
        Task {
            await tell(.unanswered)
            _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])
            asking = false
            await check()
        }
    }

    /// Whether macOS will say it at its moment, also when atlr is closed then.
    private func schedule(_ n: Notice) async -> Bool {
        // a moment that is over when macOS reads it would never come
        if n.at.timeIntervalSinceNow < 5 { return false }
        let parts = Calendar.current.dateComponents(
            [.year, .month, .day, .hour, .minute, .second], from: n.at)
        return await give(n, trigger: UNCalendarNotificationTrigger(dateMatching: parts, repeats: false))
    }

    /// You clicked it, so it was said, also when nobody saw it come (the app was closed).
    private func heard(_ key: String) {
        guard let was = log.planned.removeValue(forKey: key) else { return }
        log.add(Set(was.notice.settles), today: Day(Date()))
    }

    /// Whether macOS took the notification.
    private func give(_ n: Notice, trigger: UNNotificationTrigger?) async -> Bool {
        let content = UNMutableNotificationContent()
        content.title = n.title
        content.subtitle = n.subtitle
        content.body = n.body
        content.sound = .default
        content.userInfo = ["open": n.open]
        let request = UNNotificationRequest(identifier: n.key, content: content, trigger: trigger)
        do { try await UNUserNotificationCenter.current().add(request) } catch { return false }
        return true
    }

    // MARK: UNUserNotificationCenterDelegate

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse
    ) async {
        guard response.actionIdentifier == UNNotificationDefaultActionIdentifier,
              let open = response.notification.request.content.userInfo["open"] as? String
        else { return }
        let key = response.notification.request.identifier
        await MainActor.run {
            heard(key)
            onOpen(open)
        }
    }

    /// Shown even while atlr is the frontmost app.
    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        [.banner, .list, .sound]
    }
}
