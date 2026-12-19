// Deadline notifications: while atlr runs (its window may be closed, it stays in the menu bar)
// it asks the local server every 15 minutes, and after every wake, for the tracked and
// recommended deadlines, and posts a native notification 7 days, 2 days and on the morning of
// each (9:00). What was announced is remembered in a file, so a restart never repeats one.
// Clicking a notification opens atlr on that item. The rules are in Logic.swift.

import AppKit
@preconcurrency import UserNotifications

/// How often the schedule is checked, and how long the program list is reused (it is about
/// 10 MB and changes when the pipeline runs, a few times a day at most).
let checkInterval: TimeInterval = 15 * 60
let catalogMaxAge: TimeInterval = 6 * 3600

@MainActor
final class DeadlineNotifier: NSObject, UNUserNotificationCenterDelegate {
    private let api: SiteAPI
    private var log: SentLog
    private var catalog: [CatalogItem] = []
    private var catalogAt = Date.distantPast
    private var checking = false
    private var timer: Timer?
    /// Called with an item id when its notification is clicked.
    var onOpen: (String) -> Void = { _ in }

    init(api: SiteAPI) {
        self.api = api
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        log = SentLog(url: support.appendingPathComponent("atlr/notified.json"))
        super.init()
    }

    func start() {
        UNUserNotificationCenter.current().delegate = self
        timer = Timer.scheduledTimer(withTimeInterval: checkInterval, repeats: true) { [weak self] _ in
            Task { @MainActor in await self?.check() }
        }
        timer?.tolerance = 60
        NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification, object: nil, queue: .main
        ) { [weak self] _ in
            // the network and the server need a moment after a wake
            Task { @MainActor in
                try? await Task.sleep(nanoseconds: 20_000_000_000)
                await self?.check()
            }
        }
        Task { await check() }
    }

    /// One pass. A server that is not up is not an error here: the next pass tries again.
    func check(now: Date = Date()) async {
        if checking { return }
        checking = true
        defer { checking = false }
        do {
            let api = self.api
            if catalog.isEmpty || now.timeIntervalSince(catalogAt) > catalogMaxAge {
                let data = try await api.catalog()
                catalog = await Task.detached { parseCatalog(data) }.value
                catalogAt = now
            }
            let (state, _) = try await api.state()
            let list = candidates(catalog: catalog, tracking: parseTracking(state))
            let result = dueNotices(list, sent: log.keys, now: now)
            if result.send.isEmpty {
                if !result.mark.isEmpty { log.add(result.mark, today: Day(now)) }
                return
            }
            guard await authorized() else { return }  // asked again at the next pass
            for n in result.send { await post(n) }
            log.add(result.mark, today: Day(now))
        } catch {
            return
        }
    }

    /// True when notifications may be shown. The system's permission prompt appears here, the
    /// first time there is something to say, not at launch.
    private func authorized() async -> Bool {
        let center = UNUserNotificationCenter.current()
        let settings = await center.notificationSettings()
        switch settings.authorizationStatus {
        case .authorized, .provisional: return true
        case .notDetermined:
            return (try? await center.requestAuthorization(options: [.alert, .sound])) ?? false
        default: return false
        }
    }

    private func post(_ n: Notice) async {
        let content = UNMutableNotificationContent()
        content.title = n.title
        content.subtitle = n.subtitle
        content.body = n.body
        content.sound = .default
        content.userInfo = ["id": n.id]
        let request = UNNotificationRequest(identifier: n.key, content: content, trigger: nil)
        try? await UNUserNotificationCenter.current().add(request)
    }

    // MARK: UNUserNotificationCenterDelegate

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse
    ) async {
        guard response.actionIdentifier == UNNotificationDefaultActionIdentifier,
              let id = response.notification.request.content.userInfo["id"] as? String else { return }
        await MainActor.run { onOpen(id) }
    }

    /// Shown even while atlr is the frontmost app.
    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        [.banner, .list, .sound]
    }
}
