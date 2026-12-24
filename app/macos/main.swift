// atlr: a Dock app that shows the local atlr site (atelier serve) in its own
// window. Only http://127.0.0.1:8765 loads inside; other http(s) links go to the default
// browser. No JavaScript bridge, no file:// access, no network beyond localhost (ATS allows
// local networking only).

import AppKit
import WebKit

let siteURL = URL(string: "http://127.0.0.1:8765/")!
let serveLabel = "com.atelier.serve"
/// The offline screen retries by itself: first after 1.5 s, then 1.5x longer each time, at most
/// every 10 s. The server gets 5 s to answer before launchd is asked to start it.
let firstRetryDelay: TimeInterval = 1.5
let maxRetryDelay: TimeInterval = 10
let kickAfter: TimeInterval = 5

/// True only for the local site: plain http on 127.0.0.1, port 8765.
func isSite(_ url: URL) -> Bool {
    url.scheme == "http" && url.host == "127.0.0.1" && url.port == 8765
}

/// The one message the page may send the app: its pinned appearance, so the title bar and the
/// native screens follow it ("auto" hands the choice back to macOS). Only these three words are
/// understood; anything else is ignored. The app never runs JavaScript in the page.
let themeMessageName = "atlrTheme"

enum PageTheme: String {
    case auto, light, dark

    var appearance: NSAppearance? {
        switch self {
        case .auto: return nil
        case .light: return NSAppearance(named: .aqua)
        case .dark: return NSAppearance(named: .darkAqua)
        }
    }
}

@MainActor
final class ThemeBridge: NSObject, WKScriptMessageHandler {
    /// The page saved a mark: what is due may have changed.
    var onSaved: () -> Void = {}

    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame,
              let url = message.webView?.url, isSite(url),
              message.frameInfo.securityOrigin.host == "127.0.0.1",
              message.frameInfo.securityOrigin.port == 8765,
              let word = message.body as? String else { return }
        if word == "saved" { return onSaved() }
        guard let theme = PageTheme(rawValue: word) else { return }
        NSApp.appearance = theme.appearance
    }
}

/// True for links that belong in the default browser (http/https elsewhere, or mailto).
func isExternal(_ url: URL) -> Bool {
    guard let scheme = url.scheme?.lowercased() else { return false }
    if scheme == "mailto" { return true }
    return (scheme == "http" || scheme == "https") && url.host != nil && !isSite(url)
}

/// Hands a link to the default browser. With `background`, the browser is not brought to the
/// front (the site's ⌘-click / ⌘⏎ "background tab").
@MainActor
func openExternally(_ url: URL, background: Bool) {
    let config = NSWorkspace.OpenConfiguration()
    config.activates = !background
    NSWorkspace.shared.open(url, configuration: config, completionHandler: nil)
}

/// A colour that follows the system appearance, from the site's light and dark tokens
/// (site/style.css, DESIGN.md v9).
func siteColor(light: UInt32, dark: UInt32) -> NSColor {
    func rgb(_ v: UInt32) -> NSColor {
        NSColor(srgbRed: CGFloat((v >> 16) & 0xff) / 255, green: CGFloat((v >> 8) & 0xff) / 255,
                blue: CGFloat(v & 0xff) / 255, alpha: 1)
    }
    return NSColor(name: nil) { appearance in
        appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? rgb(dark) : rgb(light)
    }
}

let paper = siteColor(light: 0xffffff, dark: 0x21201e)
let ink = siteColor(light: 0x2b2b2b, dark: 0xe8e6e3)
let ink3 = siteColor(light: 0x666666, dark: 0xa8a398)

/// A calm built-in notice shown when the server cannot be reached. Native views, so it needs
/// no page, no script and no bridge.
@MainActor
final class OfflineView: NSView {
    let retry = NSButton(title: "Retry", target: nil, action: nil)
    private let detail = NSTextField(wrappingLabelWithString: "")

    override init(frame: NSRect) {
        super.init(frame: frame)
        wantsLayer = true
        updatePaper()

        let title = NSTextField(labelWithString: "atlr isn't running right now")
        title.font = NSFont.monospacedSystemFont(ofSize: 15, weight: .semibold)
        title.textColor = ink

        detail.font = NSFont.monospacedSystemFont(ofSize: 13, weight: .regular)
        detail.textColor = ink3
        detail.alignment = .center
        detail.preferredMaxLayoutWidth = 460

        retry.bezelStyle = .rounded
        retry.keyEquivalent = "\r"

        let stack = NSStackView(views: [title, detail, retry])
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 14
        stack.setCustomSpacing(22, after: detail)
        stack.translatesAutoresizingMaskIntoConstraints = false
        addSubview(stack)
        NSLayoutConstraint.activate([
            stack.centerXAnchor.constraint(equalTo: centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: centerYAnchor),
            stack.widthAnchor.constraint(lessThanOrEqualToConstant: 480),
        ])
        setMessage(nil)
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        updatePaper()
    }

    /// A layer's CGColor is a snapshot, so it is resolved again for the current appearance.
    private func updatePaper() {
        effectiveAppearance.performAsCurrentDrawingAppearance {
            layer?.backgroundColor = paper.cgColor
        }
    }

    func setMessage(_ reason: String?) {
        var text = "The local server at 127.0.0.1:8765 didn't answer. "
            + "It usually starts by itself at login; you can also run `atelier serve` in the "
            + "repository folder.\n\natlr keeps trying and opens the site as soon as it answers."
        if let reason { text += "\n\n(\(reason))" }
        detail.stringValue = text
    }
}

/// The site's sidebar width in CSS pixels (style.css --side-w): 224, folded to 78 in the app
/// below 1180 (the folded column grows from 56 to hold the window's buttons).
func sidebarWidth(forWindowWidth width: CGFloat) -> CGFloat { width < 1180 ? 78 : 224 }

/// The title bar is part of the page (v17): the window's buttons sit over the sidebar's top row.
/// The web view takes every mouse-down, so this strip over that row alone (never the top bar's
/// controls) moves the window, and a double-click does what System Settings says (Desktop & Dock,
/// "Double-click a window's title bar to": zoom, minimize or nothing).
@MainActor
final class DragStrip: NSView {
    override var mouseDownCanMoveWindow: Bool { true }

    override func mouseDown(with event: NSEvent) {
        guard let window else { return }
        if event.clickCount == 2 {
            switch UserDefaults.standard.string(forKey: "AppleActionOnDoubleClick") ?? "Maximize" {
            case "Minimize": window.performMiniaturize(nil)
            case "None": break
            default: window.performZoom(nil)
            }
            return
        }
        window.performDrag(with: event)
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate,
    WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate
{
    private var window: NSWindow!
    private var webView: WKWebView!
    private let themeBridge = ThemeBridge()
    private var offline: OfflineView!
    private var dragStrip: DragStrip!
    private var kickedServer = false
    private var waitingForServer = false
    private var waitStarted = Date()
    private var retryDelay = firstRetryDelay
    private var retryWork: DispatchWorkItem?
    private var pendingURL: URL?
    private var statusItem: NSStatusItem!
    private var quickAdd: QuickAddPanel!
    private var notifier: DeadlineNotifier!
    private let blockedItem = NSMenuItem()
    private let damagedItem = NSMenuItem()
    private let silentItem = NSMenuItem()

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.mainMenu = buildMenu()
        // The login job opens atlr without a window; macOS, reopening what was open, would open one.
        NSApp.disableRelaunchOnLogin()
        // a second copy that quit itself (`leaveToAnotherCopy`)
        DistributedNotificationCenter.default().addObserver(
            self, selector: #selector(showWindowAction(_:)), name: showName, object: nil)

        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()  // keeps the site's localStorage between launches
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.userContentController.add(themeBridge, name: themeMessageName)
        // The page reads this to keep the window buttons' row free (theme.js: "in-mac-app").
        config.applicationNameForUserAgent = "atlr-mac"
        webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = false
        webView.allowsMagnification = true
        webView.autoresizingMask = [.width, .height]

        offline = OfflineView(frame: .zero)
        offline.autoresizingMask = [.width, .height]
        offline.retry.target = self
        offline.retry.action = #selector(retry(_:))
        offline.isHidden = true

        let content = NSView(frame: NSRect(x: 0, y: 0, width: 1440, height: 900))
        webView.frame = content.bounds
        offline.frame = content.bounds
        content.addSubview(webView)
        content.addSubview(offline)
        dragStrip = DragStrip(frame: .zero)
        dragStrip.autoresizingMask = [.minYMargin]  // stays at the top-left as the window grows
        content.addSubview(dragStrip)

        // v17: no separate title bar. The page runs to the top edge (full-size content view)
        // under a transparent bar with no title text; the buttons float over the sidebar.
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1440, height: 900),
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered, defer: false)
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.title = "atlr"  // still named in the Window menu, Mission Control and the Dock
        window.contentView = content
        window.minSize = NSSize(width: 720, height: 420)
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.tabbingMode = .disallowed
        window.center()
        window.setFrameAutosaveName("AtelierMainWindow")  // restores and remembers size/position
        layoutDragStrip()
        // `open -g -a atlr --args --background` (a login job) starts in the menu bar only.
        let background = CommandLine.arguments.contains("--background")
        if background {
            NSApp.setActivationPolicy(.accessory)
        } else {
            window.makeKeyAndOrderFront(nil)
            window.makeFirstResponder(webView)
        }

        load()
        setUpMenuBarAndNotifications()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if !hasVisibleWindows { showWindow() }
        return true
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        if window.isVisible && offline.isHidden { window.makeFirstResponder(webView) }
    }

    private func showWindow() {
        NSApp.setActivationPolicy(.regular)  // the Dock icon is back while the window is open
        if #available(macOS 14, *) { NSApp.activate() } else { NSApp.activate(ignoringOtherApps: true) }
        window.makeKeyAndOrderFront(nil)
        window.makeFirstResponder(offline.isHidden ? webView : offline.retry)
    }

    // MARK: loading and the server-down path

    private func load() {
        let url = pendingURL ?? siteURL  // a notification clicked while the site was down
        pendingURL = nil
        webView.load(URLRequest(url: url, cachePolicy: .reloadRevalidatingCacheData,
                                timeoutInterval: 10))
    }

    @objc func reload(_ sender: Any?) {
        if !offline.isHidden || webView.url == nil || !isSite(webView.url!) {
            retry(sender)
        } else {
            webView.reload()
        }
    }

    @objc func retry(_ sender: Any?) {
        stopAutoRetry()
        offline.retry.isEnabled = false
        load()
    }

    @objc func showWindowAction(_ sender: Any?) { showWindow() }

    /// View > Research … Settings (⌘1–⌘5, Settings ⌘,): the page is the site URL's fragment; the site switches
    /// tabs on hashchange (or reads the fragment when it loads), so no JavaScript bridge.
    @objc func showPage(_ sender: NSMenuItem) {
        guard let page = sender.representedObject as? String,
              var parts = URLComponents(url: siteURL, resolvingAgainstBaseURL: false) else { return }
        parts.fragment = page
        guard let url = parts.url else { return }
        showWindow()
        if !offline.isHidden { return retry(sender) }
        webView.load(URLRequest(url: url))
    }

    private func showOffline(_ error: Error) {
        offline.setMessage(error.localizedDescription)
        offline.retry.isEnabled = true
        offline.isHidden = false
        webView.isHidden = true
        window.makeFirstResponder(offline.retry)
        scheduleAutoRetry()
    }

    /// While the offline screen shows, asks the server again after `retryDelay` (1.5 s, growing
    /// 1.5x up to 10 s) and loads the site as soon as it answers. Retry still works at any time.
    private func scheduleAutoRetry() {
        retryWork?.cancel()
        let work = DispatchWorkItem { [weak self] in
            guard let self, !self.offline.isHidden else { return }
            self.probeServer { up, error in
                guard !self.offline.isHidden else { return }
                if up {
                    self.stopAutoRetry()
                    self.load()
                } else {
                    self.growRetryDelay()
                    if let error { self.offline.setMessage(error.localizedDescription) }
                    self.kickOnce()
                    self.scheduleAutoRetry()
                }
            }
        }
        retryWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + retryDelay, execute: work)
    }

    private func growRetryDelay() {
        retryDelay = min(retryDelay * 1.5, maxRetryDelay)
    }

    /// Ends the automatic retries (the site loaded, or Retry was pressed) and resets the delay.
    private func stopAutoRetry() {
        retryWork?.cancel()
        retryWork = nil
        retryDelay = firstRetryDelay
    }

    /// One HEAD request to the site; `up` is true when the server answered at all.
    private func probeServer(_ done: @escaping @MainActor (Bool, Error?) -> Void) {
        var request = URLRequest(url: siteURL, cachePolicy: .reloadIgnoringLocalCacheData,
                                 timeoutInterval: 2)
        request.httpMethod = "HEAD"
        URLSession.shared.dataTask(with: request) { _, response, error in
            let up = (response as? HTTPURLResponse) != nil && error == nil
            Task { @MainActor in done(up, error) }
        }.resume()
    }

    private func kickOnce() {
        if kickedServer { return }
        kickedServer = true
        kickstartServer()
    }

    /// Runs `launchctl kickstart gui/$UID/com.atelier.serve` once per launch (starts the job
    /// if it is loaded but not running; never restarts a running one). Fixed arguments, no
    /// shell, and only this one label.
    private func kickstartServer() {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        task.arguments = ["kickstart", "gui/\(getuid())/\(serveLabel)"]
        task.standardOutput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        try? task.run()
    }

    private func isConnectionError(_ error: Error) -> Bool {
        let ns = error as NSError
        guard ns.domain == NSURLErrorDomain else { return false }
        return [NSURLErrorCannotConnectToHost, NSURLErrorTimedOut,
                NSURLErrorNetworkConnectionLost, NSURLErrorCannotFindHost,
                NSURLErrorNotConnectedToInternet, NSURLErrorBadServerResponse]
            .contains(ns.code)
    }

    private func handleLoadFailure(_ error: Error) {
        let ns = error as NSError
        // A navigation we cancelled ourselves (external link, download) is not a failure.
        if ns.domain == NSURLErrorDomain && ns.code == NSURLErrorCancelled { return }
        if ns.domain == "WebKitErrorDomain" && ns.code == 102 { return }  // frame load interrupted
        if waitingForServer { return }
        if isConnectionError(error) && offline.isHidden && !kickedServer {
            waitingForServer = true
            waitStarted = Date()
            pollServer(lastError: error)
            return
        }
        showOffline(error)
    }

    /// The server may still be starting (at login launchd can take a few seconds, or restart
    /// it after a failed first try): ask every second, and after `kickAfter` seconds ask
    /// launchd to start it and show the offline screen, which keeps trying by itself.
    private func pollServer(lastError: Error) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.0) { [weak self] in
            guard let self else { return }
            self.probeServer { up, error in
                if up {
                    self.waitingForServer = false
                    self.load()
                } else if Date().timeIntervalSince(self.waitStarted) < kickAfter {
                    self.pollServer(lastError: error ?? lastError)
                } else {
                    self.waitingForServer = false
                    self.kickOnce()
                    self.showOffline(error ?? lastError)
                }
            }
        }
    }

    // MARK: WKNavigationDelegate

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else { return decisionHandler(.cancel) }
        // Never read navigationAction.sourceFrame.request: WebKit hands back a nil request for
        // the app's own first load, and bridging it to URLRequest traps.
        if navigationAction.shouldPerformDownload {
            // The site's export: a blob: URL it made itself ("blob:http://127.0.0.1:8765/<id>"),
            // saved to ~/Downloads.
            let origin = url.scheme == "blob"
                ? URL(string: String(url.absoluteString.dropFirst("blob:".count))) : nil
            let ok = origin.map(isSite) ?? isSite(url)
            return decisionHandler(ok ? .download : .cancel)
        }
        if isSite(url) { return decisionHandler(.allow) }
        if isExternal(url) && navigationAction.navigationType == .linkActivated {
            openExternally(url, background: navigationAction.modifierFlags.contains(.command))
        }
        decisionHandler(.cancel)  // nothing else loads inside the app
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction,
                 didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        stopAutoRetry()
        offline.isHidden = true
        webView.isHidden = false
        if window.isKeyWindow || window.isVisible { window.makeFirstResponder(webView) }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        handleLoadFailure(error)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        handleLoadFailure(error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        load()
    }

    // MARK: WKUIDelegate (target=_blank links, file picker)

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        // The site opens every outside link with target=_blank. They never get a window here:
        // http(s) and mailto go to the default browser, ⌘-click / ⌘⏎ without focusing it.
        if let url = navigationAction.request.url {
            if isExternal(url) {
                openExternally(url, background: navigationAction.modifierFlags.contains(.command))
            } else if isSite(url) {
                webView.load(URLRequest(url: url))
            }
        }
        return nil
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor ([URL]?) -> Void) {
        // The site's "import" button: a normal file picker, only for the user's chosen file.
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: window) { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }

    // MARK: WKDownloadDelegate (the site's export)

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String,
                  completionHandler: @escaping @MainActor (URL?) -> Void) {
        let downloads = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0]
        var name = (suggestedFilename as NSString).lastPathComponent
        // Only plain data files: anything else (no name, a dotfile, .app, .command...) becomes
        // atlr-export.json.
        let allowedExtensions: Set<String> = ["json", "csv", "txt", "ics"]
        if name.hasPrefix(".")
            || !allowedExtensions.contains((name as NSString).pathExtension.lowercased()) {
            name = "atlr-export.json"
        }
        let base = (name as NSString).deletingPathExtension
        let ext = (name as NSString).pathExtension
        var target = downloads.appendingPathComponent(name)
        var n = 2
        while FileManager.default.fileExists(atPath: target.path) {
            target = downloads.appendingPathComponent("\(base) \(n).\(ext)")
            n += 1
        }
        completionHandler(target)
    }

    // MARK: menu bar, notifications and quick add

    private func setUpMenuBarAndNotifications() {
        let api = SiteAPI(base: siteURL)

        quickAdd = QuickAddPanel(api: api)
        quickAdd.onSaved = { [weak self] in
            self?.webView.reload()  // shows the new entry
            Task { @MainActor in await self?.notifier.check() }
        }
        quickAdd.onClosed = { [weak self] in
            if let self, !self.window.isVisible { NSApp.hide(nil) }  // focus goes back
        }
        let hotKeyWorks = GlobalHotKey.register { [weak self] in
            Task { @MainActor in self?.quickAdd.toggle() }
        }

        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let button = statusItem.button {
            let image = NSImage(systemSymbolName: "checklist", accessibilityDescription: "atlr")
            image?.isTemplate = true  // monochrome, follows the menu bar's light and dark
            button.image = image
            button.setAccessibilityLabel("atlr")
            button.toolTip = "atlr"
        }
        let menu = NSMenu()
        let add = NSMenuItem(title: "Quick add…", action: #selector(showQuickAdd(_:)),
                             keyEquivalent: hotKeyWorks ? " " : "")
        add.keyEquivalentModifierMask = [.control, .option]  // shown as ⌃⌥Space
        add.target = self
        menu.addItem(add)
        let open = NSMenuItem(title: "Open atlr", action: #selector(showWindowAction(_:)),
                              keyEquivalent: "")
        open.target = self
        menu.addItem(open)
        blockedItem.action = #selector(openNotificationSettings(_:))
        blockedItem.target = self
        blockedItem.isHidden = true  // shown only while macOS lets none through
        menu.addItem(blockedItem)
        damagedItem.action = #selector(openStatus(_:))
        damagedItem.target = self
        damagedItem.isHidden = true
        menu.addItem(damagedItem)
        silentItem.action = #selector(showWindowAction(_:))  // the window starts the server if it can
        silentItem.target = self
        silentItem.isHidden = true
        menu.addItem(silentItem)
        if !hotKeyWorks {
            let note = NSMenuItem(title: "Shortcut ⌃⌥Space is taken by another app", action: nil,
                                  keyEquivalent: "")
            note.isEnabled = false
            menu.addItem(.separator())
            menu.addItem(note)
        }
        menu.addItem(.separator())
        menu.addItem(NSMenuItem(title: "Quit atlr", action: #selector(NSApplication.terminate(_:)),
                                keyEquivalent: ""))
        statusItem.menu = menu

        notifier = DeadlineNotifier(api: api)
        notifier.onOpen = { [weak self] fragment in self?.openPage(fragment) }
        notifier.onPermission = { [weak self] now in
            self?.blockedItem.title = now.words ?? ""
            self?.blockedItem.isHidden = now.words == nil
        }
        notifier.onNotice = { [weak self] words in
            self?.damagedItem.title = words.components(separatedBy: ". ").first ?? ""
            self?.damagedItem.isHidden = words.isEmpty
        }
        notifier.onSilence = { [weak self] why in
            self?.silentItem.title = why?.words ?? ""
            self?.silentItem.isHidden = why == nil
        }
        themeBridge.onSaved = { [weak self] in Task { @MainActor in await self?.notifier.check() } }
        notifier.start()
    }

    @objc func showQuickAdd(_ sender: Any?) { quickAdd.toggle() }

    /// The page's Status says the rest.
    @objc func openStatus(_ sender: Any?) { openPage("status") }

    /// System Settings › Notifications, where atlr's can be turned on.
    @objc func openNotificationSettings(_ sender: Any?) {
        let pane = "x-apple.systempreferences:com.apple.Notifications-Settings.extension"
        if let url = URL(string: pane) { NSWorkspace.shared.open(url) }
    }

    /// A clicked notification: bring atlr up on that item or page ("#item=<id>", "#deadlines").
    private func openPage(_ fragment: String) {
        guard let url = pageURL(fragment, base: siteURL) else { return }
        showWindow()
        if !offline.isHidden {
            pendingURL = url
            return retry(nil)
        }
        webView.load(URLRequest(url: url))
    }

    // MARK: NSWindowDelegate

    /// The strip covers the sidebar's part of the title bar: as tall as the bar the buttons sit
    /// in (their container's height, 28 on current macOS) and as wide as the sidebar.
    private func layoutDragStrip() {
        guard let content = window.contentView else { return }
        let bar = window.standardWindowButton(.closeButton)?.superview?.frame.height ?? 28
        let height = min(max(bar, 28), 52)
        dragStrip.frame = NSRect(x: 0, y: content.bounds.height - height,
                                 width: sidebarWidth(forWindowWidth: content.bounds.width),
                                 height: height)
    }

    func windowDidResize(_ notification: Notification) { layoutDragStrip() }

    /// Closing the window leaves atlr running in the menu bar (no Dock icon) so the deadline
    /// notifications keep coming; Quit is in the menu-bar menu and ⌘Q.
    func windowWillClose(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
    }

    func windowDidBecomeKey(_ notification: Notification) {
        if offline.isHidden { window.makeFirstResponder(webView) }
    }

    // MARK: menu

    private func buildMenu() -> NSMenu {
        let main = NSMenu()

        func submenu(_ title: String, _ items: [NSMenuItem]) -> NSMenuItem {
            let holder = NSMenuItem(title: title, action: nil, keyEquivalent: "")
            let menu = NSMenu(title: title)
            items.forEach(menu.addItem)
            holder.submenu = menu
            return holder
        }
        func item(_ title: String, _ action: Selector?, _ key: String,
                  _ mods: NSEvent.ModifierFlags = .command, target: AnyObject? = nil) -> NSMenuItem {
            let it = NSMenuItem(title: title, action: action, keyEquivalent: key)
            it.keyEquivalentModifierMask = mods
            it.target = target
            return it
        }

        // Settings… ⌘, where every Mac app keeps it (the site's own key for Settings is ",")
        let settings = item("Settings…", #selector(showPage(_:)), ",", target: self)
        settings.representedObject = "settings"
        let services = NSMenu()
        let servicesItem = NSMenuItem(title: "Services", action: nil, keyEquivalent: "")
        servicesItem.submenu = services
        NSApp.servicesMenu = services

        main.addItem(submenu("atlr", [
            item("About atlr", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), ""),
            .separator(),
            settings,
            .separator(),
            servicesItem,
            .separator(),
            item("Hide atlr", #selector(NSApplication.hide(_:)), "h"),
            item("Hide Others", #selector(NSApplication.hideOtherApplications(_:)), "h",
                 [.command, .option]),
            item("Show All", #selector(NSApplication.unhideAllApplications(_:)), ""),
            .separator(),
            item("Quit atlr", #selector(NSApplication.terminate(_:)), "q"),
        ]))
        main.addItem(submenu("File", [
            item("Close Window", #selector(NSWindow.performClose(_:)), "w"),
        ]))
        main.addItem(submenu("Edit", [
            item("Undo", Selector(("undo:")), "z"),
            item("Redo", Selector(("redo:")), "z", [.command, .shift]),
            .separator(),
            item("Cut", #selector(NSText.cut(_:)), "x"),
            item("Copy", #selector(NSText.copy(_:)), "c"),
            item("Paste", #selector(NSText.paste(_:)), "v"),
            item("Paste and Match Style", #selector(NSTextView.pasteAsPlainText(_:)), "v",
                 [.command, .option, .shift]),
            item("Delete", #selector(NSText.delete(_:)), ""),
            item("Select All", #selector(NSText.selectAll(_:)), "a"),
        ]))
        // v17: the sidebar's pages in its order with its keys (⌘1–⌘5); a page's tabs follow it,
        // indented and without a key. Settings is ⌘, in the atlr menu, where macOS puts it.
        // Done (v18) is To do's last section, not a tab: #done lands the cursor on it.
        let pages = [
            ("Research", "research", "1"), ("Starred", "starred", ""), ("Email list", "email", ""),
            ("To do", "todo", "2"), ("Applications", "applications", ""), ("Done", "done", ""),
            ("Opportunities", "deadlines", "3"),
            ("Status", "status", "4"), ("You", "you", "5"), ("Settings", "settings", ""),
        ]
        let tabs: Set<String> = ["starred", "email", "applications", "done"]
        let pageItems: [NSMenuItem] = pages.map { page in
            let (title, fragment, key) = page
            let it = item(title, #selector(showPage(_:)), key, target: self)
            it.representedObject = fragment
            if tabs.contains(fragment) { it.indentationLevel = 1 }
            return it
        }
        main.addItem(submenu("View", Array(pageItems[..<7]) + [.separator()] + Array(pageItems[7...]) + [
            .separator(),
            item("Reload", #selector(reload(_:)), "r", target: self),
            .separator(),
            item("Actual Size", #selector(WKWebView.resetMagnification(_:)), "0"),
            .separator(),
            item("Enter Full Screen", #selector(NSWindow.toggleFullScreen(_:)), "f",
                 [.command, .control]),
        ]))
        let windowMenu = submenu("Window", [
            item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"),
            item("Zoom", #selector(NSWindow.performZoom(_:)), ""),
            .separator(),
            item("atlr", #selector(showWindowAction(_:)), "", target: self),
        ])
        NSApp.windowsMenu = windowMenu.submenu
        main.addItem(windowMenu)
        return main
    }
}

extension WKWebView {
    @objc func resetMagnification(_ sender: Any?) { magnification = 1.0 }
}

let showName = Notification.Name("local.atelier.app.show")

/// macOS starts a second atlr for another copy of the app. One stays (`copyThatStays`): when that is
/// another one, it shows its window (not at login) and this one is gone; else the others quit.
@MainActor
func leaveToAnotherCopy() {
    let me = NSRunningApplication.current
    guard let id = Bundle.main.bundleIdentifier else { return }
    let others = NSRunningApplication.runningApplications(withBundleIdentifier: id)
        .filter { $0 != me && !$0.isTerminated }
    let copies = (others + [me]).map {
        Copy(path: $0.bundleURL?.path ?? "", started: $0.launchDate ?? Date(), pid: $0.processIdentifier)
    }
    guard !others.isEmpty, let stays = copyThatStays(copies) else { return }
    if stays.pid == me.processIdentifier { return others.forEach { $0.terminate() } }
    if !CommandLine.arguments.contains("--background") {
        if #available(macOS 14, *) { NSApplication.shared.yieldActivation(toApplicationWithBundleIdentifier: id) }
        DistributedNotificationCenter.default().postNotificationName(showName, object: nil, deliverImmediately: true)
        others.first { $0.processIdentifier == stays.pid }?.activate()
    }
    exit(0)
}

let app = NSApplication.shared
leaveToAnotherCopy()
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
