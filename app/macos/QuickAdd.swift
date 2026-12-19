// Quick add: a global shortcut (Control-Option-Space, Carbon RegisterEventHotKey, which needs no
// Accessibility permission) and a small floating panel. Paste a link or type a title, optionally
// a date and a note; Return saves it to To do through the site's own save path (Site.swift),
// Escape closes. The panel only ever appears from the shortcut or the menu-bar item.

import AppKit
import Carbon

// MARK: the global shortcut

/// Called on the main queue when the shortcut is pressed. Set once, before registering.
nonisolated(unsafe) private var hotKeyAction: (@Sendable () -> Void)?

enum GlobalHotKey {
    private nonisolated(unsafe) static var ref: EventHotKeyRef?
    private nonisolated(unsafe) static var handler: EventHandlerRef?

    /// Registers Control-Option-Space. False when another app already owns that combination.
    static func register(_ action: @escaping @Sendable () -> Void) -> Bool {
        hotKeyAction = action
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard),
                                 eventKind: UInt32(kEventHotKeyPressed))
        let installed = InstallEventHandler(
            GetApplicationEventTarget(),
            { _, _, _ in
                DispatchQueue.main.async { hotKeyAction?() }
                return noErr
            }, 1, &spec, nil, &handler)
        guard installed == noErr else { return false }
        let id = EventHotKeyID(signature: OSType(0x6174_6c72), id: 1)  // 'atlr'
        return RegisterEventHotKey(UInt32(kVK_Space), UInt32(controlKey | optionKey), id,
                                   GetApplicationEventTarget(), 0, &ref) == noErr
    }
}

// MARK: the panel

private final class KeyPanel: NSPanel {
    var onCancel: () -> Void = {}
    override var canBecomeKey: Bool { true }
    override func cancelOperation(_ sender: Any?) { onCancel() }  // Escape
}

@MainActor
final class QuickAddPanel: NSObject {
    private let api: SiteAPI
    private let panel: KeyPanel
    private let first = NSTextField()
    private let date = NSTextField()
    private let note = NSTextField()
    private let message = NSTextField(labelWithString: "")
    private let addButton = NSButton(title: "Add to To do", target: nil, action: nil)
    private let cancelButton = NSButton(title: "Cancel", target: nil, action: nil)
    private var saving = false
    /// Called after a successful save (the app reloads the page so it shows the new entry).
    var onSaved: () -> Void = {}
    /// Called when the panel has closed (the app hands the focus back if it has no window open).
    var onClosed: () -> Void = {}
    private let errorColor = NSColor(name: nil) {
        $0.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
            ? NSColor(srgbRed: 1, green: 0.54, blue: 0.5, alpha: 1)
            : NSColor(srgbRed: 0.65, green: 0.1, blue: 0.08, alpha: 1)
    }

    init(api: SiteAPI) {
        self.api = api
        panel = KeyPanel(contentRect: NSRect(x: 0, y: 0, width: 520, height: 236),
                         styleMask: [.titled, .closable, .fullSizeContentView],
                         backing: .buffered, defer: false)
        super.init()
        build()
    }

    private func field(_ f: NSTextField, _ placeholder: String, label: String) {
        f.placeholderString = placeholder
        f.setAccessibilityLabel(label)
        f.font = .systemFont(ofSize: 14)
        f.lineBreakMode = .byTruncatingTail
        f.usesSingleLineMode = true
        f.cell?.isScrollable = true
        f.target = self
        f.action = #selector(add)  // Return in any field saves
    }

    private func build() {
        panel.title = "Quick add"
        panel.titleVisibility = .hidden
        panel.titlebarAppearsTransparent = true
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.hidesOnDeactivate = false
        panel.isReleasedWhenClosed = false
        panel.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        panel.standardWindowButton(.miniaturizeButton)?.isHidden = true
        panel.standardWindowButton(.zoomButton)?.isHidden = true
        panel.onCancel = { [weak self] in self?.close() }
        panel.setAccessibilityLabel("Quick add to atlr")

        field(first, "Link or title", label: "Link or title")
        field(date, "Date, optional: Jan 31, 1/31 or 2027-01-31", label: "Date, optional")
        field(note, "Note, optional", label: "Note, optional")

        let heading = NSTextField(labelWithString: "Quick add to To do")
        heading.font = .systemFont(ofSize: 13, weight: .semibold)
        heading.textColor = .secondaryLabelColor

        message.font = .systemFont(ofSize: 12)
        message.textColor = errorColor
        message.lineBreakMode = .byTruncatingTail
        message.setAccessibilityRole(.staticText)

        addButton.bezelStyle = .rounded
        addButton.keyEquivalent = "\r"
        addButton.target = self
        addButton.action = #selector(add)
        cancelButton.bezelStyle = .rounded
        cancelButton.keyEquivalent = "\u{1b}"
        cancelButton.target = self
        cancelButton.action = #selector(cancel)

        let hint = NSTextField(labelWithString: "Return adds, Esc closes")
        hint.font = .systemFont(ofSize: 12)
        hint.textColor = .secondaryLabelColor
        let spacer = NSView()
        spacer.setContentHuggingPriority(.defaultLow, for: .horizontal)
        let buttons = NSStackView(views: [hint, spacer, cancelButton, addButton])
        buttons.spacing = 8

        let stack = NSStackView(views: [heading, first, date, note, message, buttons])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 10
        stack.setCustomSpacing(14, after: heading)
        stack.setCustomSpacing(6, after: note)
        stack.translatesAutoresizingMaskIntoConstraints = false

        let glass = NSVisualEffectView()
        glass.material = .popover
        glass.state = .active
        glass.blendingMode = .behindWindow
        glass.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: glass.leadingAnchor, constant: 20),
            stack.trailingAnchor.constraint(equalTo: glass.trailingAnchor, constant: -20),
            stack.topAnchor.constraint(equalTo: glass.topAnchor, constant: 30),
            stack.bottomAnchor.constraint(equalTo: glass.bottomAnchor, constant: -16),
            first.widthAnchor.constraint(equalTo: stack.widthAnchor),
            date.widthAnchor.constraint(equalTo: stack.widthAnchor),
            note.widthAnchor.constraint(equalTo: stack.widthAnchor),
            buttons.widthAnchor.constraint(equalTo: stack.widthAnchor),
            message.widthAnchor.constraint(equalTo: stack.widthAnchor),
        ])
        panel.contentView = glass
        panel.initialFirstResponder = first
    }

    /// Opens the panel with empty fields, in front, ready to type. A second press of the
    /// shortcut while it is open closes it again.
    func toggle() {
        if panel.isVisible { return close() }
        for f in [first, date, note] { f.stringValue = "" }
        message.stringValue = ""
        message.textColor = errorColor
        setBusy(false)
        // a little above the middle of the screen the pointer is on, like Spotlight
        let screen = NSScreen.screens.first { NSMouseInRect(NSEvent.mouseLocation, $0.frame, false) }
            ?? NSScreen.main
        if let area = screen?.visibleFrame {
            let size = panel.frame.size
            panel.setFrameOrigin(NSPoint(x: area.midX - size.width / 2,
                                         y: area.midY + area.height * 0.12 - size.height / 2))
        } else {
            panel.center()
        }
        if #available(macOS 14, *) { NSApp.activate() } else { NSApp.activate(ignoringOtherApps: true) }
        panel.makeKeyAndOrderFront(nil)
        panel.makeFirstResponder(first)
    }

    func close() {
        panel.orderOut(nil)
        onClosed()
    }

    private func setBusy(_ busy: Bool) {
        saving = busy
        for f in [first, date, note] { f.isEnabled = !busy }
        addButton.isEnabled = !busy
    }

    @objc private func cancel(_ sender: Any?) { close() }

    @objc private func add(_ sender: Any?) {
        if saving { return }
        let parsed = parseQuickAdd(first: first.stringValue, date: date.stringValue,
                                   note: note.stringValue, today: Day(Date()))
        let entry: QuickEntry
        switch parsed {
        case .failure(let e):
            message.textColor = errorColor
            message.stringValue = e.localizedDescription
            panel.makeFirstResponder(e == .empty ? first : date)
            return
        case .success(let ok): entry = ok
        }
        message.textColor = .secondaryLabelColor
        message.stringValue = "Saving..."
        setBusy(true)
        let api = self.api
        Task {
            do {
                try await api.add(entry)
                message.stringValue = "Added to To do."
                onSaved()
                try? await Task.sleep(nanoseconds: 600_000_000)
                close()
            } catch {
                message.textColor = errorColor
                message.stringValue = error.localizedDescription
                setBusy(false)
                panel.makeFirstResponder(first)
            }
        }
    }
}
