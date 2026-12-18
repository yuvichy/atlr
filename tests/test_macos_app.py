"""Sanity checks for the macOS Dock app (app/macos): Info.plist, build script and the Swift
source's navigation limits. The app itself is built by app/macos/build.sh, not by pytest."""

import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from site_fixtures import write_demo2

from atelier.server import TrackingStore, make_server

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None,
    reason="the Swift menu-bar app builds on macOS with swiftc only",
)

APP_DIR = Path(__file__).resolve().parent.parent / "app" / "macos"


def _plist() -> dict[str, Any]:
    with (APP_DIR / "Info.plist").open("rb") as fh:
        data: dict[str, Any] = plistlib.load(fh)
    return data


def test_bundle_identity() -> None:
    plist = _plist()
    assert plist["CFBundleIdentifier"] == "local.atelier.app"  # kept across the rename
    assert plist["CFBundleName"] == "atlr"
    assert plist["CFBundleDisplayName"] == "atlr"
    assert plist["CFBundleExecutable"] == "atlr"
    assert plist["CFBundlePackageType"] == "APPL"
    assert plist["CFBundleIconFile"] == "atlr"
    assert plist["LSFileQuarantineEnabled"] is True  # exported files get the quarantine flag


def test_minimum_system_version() -> None:
    version = _plist()["LSMinimumSystemVersion"]
    assert re.fullmatch(r"\d+\.\d+", version)
    assert int(version.split(".")[0]) >= 13  # WKDownload and OpenConfiguration need 11.3+


def test_ats_allows_only_local_networking() -> None:
    ats = _plist()["NSAppTransportSecurity"]
    assert ats == {"NSAllowsLocalNetworking": True}


def test_build_script() -> None:
    script = APP_DIR / "build.sh"
    assert os.access(script, os.X_OK)
    text = script.read_text()
    assert text.startswith("#!/usr/bin/env bash")
    assert "set -euo pipefail" in text
    assert 'HERE="$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd -P)"' in text
    # An empty array is unset under bash 3.2's set -u: every use needs the +-guard.
    assert text.count('${OVERLAY[@]+"${OVERLAY[@]}"}') == 2
    assert text.count("OVERLAY[@]") == 4
    assert "codesign --force --sign -" in text
    assert '"$HERE/Info.plist"' in text
    assert 'DEST_DIR="$HOME/Applications"' in text
    assert 'mkdir -p "$DEST_DIR"' in text
    assert 'APP="$BUILD/atlr.built"' in text
    assert 'TARGET_APP="$DEST_DIR/atlr.app"' in text
    assert 'OLD_APP="$DEST_DIR/Atelier.app"' in text
    # The only deletions are its own build folder (before and after), a previous copy of this same
    # app and the app's old name, each only after its bundle id matched.
    removals = [line.strip() for line in text.splitlines() if re.search(r"\brm\b", line)]
    own_build = 'rm -rf "$BUILD"'
    assert removals == [own_build, 'rm -rf "$TARGET_APP"', 'rm -rf "$OLD_APP"', own_build]
    assert 'if [[ "$OLD_ID" != "$BUNDLE_ID" ]]' in text
    old = text[text.index('if [[ -e "$OLD_APP" ]]') :]
    assert old.index('[[ "$OLD_NAME_ID" == "$BUNDLE_ID" ]]') < old.index('rm -rf "$OLD_APP"')


def _stub(folder: Path, name: str, script: str) -> Path:
    folder.mkdir(exist_ok=True)
    file = folder / name
    file.write_text("#!/bin/bash\n" + script)
    file.chmod(0o755)
    return file


def _build(tmp_path: Path, *options: str) -> tuple[Path, Path, list[str], str]:
    """build.sh from a copy of its folder into a home of its own, with tools that only leave a file
    where theirs would be: (that copy, the home, what Launch Services was told, the output)."""
    here, home, bin_ = tmp_path / "macos", tmp_path / "home", tmp_path / "bin"
    if not here.exists():
        shutil.copytree(APP_DIR, here, ignore=shutil.ignore_patterns("build"))
    home.mkdir(exist_ok=True)
    out = 'for a; do [[ "$was" == -o ]] && printf "#!/bin/bash\\n" > "$a" && chmod +x "$a"; was="$a"; done\n'
    _stub(bin_, "swiftc", out)
    _stub(bin_, "iconutil", out)
    _stub(bin_, "codesign", "true\n")
    told = tmp_path / "told"
    told.write_text("")
    known = [
        home / "Applications/atlr.app",
        tmp_path / "other/build/atlr.app",
        tmp_path / "gone/atlr.app",
    ]
    known[1].mkdir(parents=True, exist_ok=True)
    dump = "".join(f"path:    {path} (0x1f4)\\n" for path in known)
    register = _stub(
        bin_, "lsregister", f'echo "$@" >> "{told}"\n[[ "$1" == -dump ]] && printf "{dump}"\ntrue\n'
    )
    env = {**os.environ, "HOME": str(home), "PATH": f"{bin_}:{os.environ['PATH']}"}
    done = subprocess.run(
        [str(here / "build.sh"), *options],
        capture_output=True,
        text=True,
        check=False,
        env={**env, "ATLR_LSREGISTER": str(register)},
    )
    assert done.returncode == 0, done.stderr
    return here, home, told.read_text().splitlines(), done.stdout + done.stderr


def test_the_build_leaves_one_copy_that_macos_can_open(tmp_path: Path) -> None:
    """Four copies stood in project folders with the id of the installed one, two of them with the old
    notifier: macOS may open any of them."""
    old = tmp_path / "macos/build/atlr.app"
    here, home, told, said = _build(tmp_path)
    (home / "Applications/atlr.app/Contents/old").write_text("")
    old.mkdir(parents=True)  # as the script before this one left it
    here, home, told, said = _build(tmp_path)
    assert (home / "Applications/atlr.app/Contents/MacOS/atlr").exists()
    assert not (home / "Applications/atlr.app/Contents/old").exists()
    assert not (here / "build").exists()
    assert told == [f"-u {old}", f"-f {home}/Applications/atlr.app", "-dump"]
    # another one is named, not touched; one that is gone is not
    other = tmp_path / "other/build/atlr.app"
    assert f"another copy that macOS could open instead: {other}" in said and "gone/" not in said
    assert other.exists() and said.count("another copy") == 1


def test_a_build_without_an_installation_is_no_app_yet(tmp_path: Path) -> None:
    here, home, told, _ = _build(tmp_path, "--no-install")
    assert (here / "build/atlr.built/Contents/MacOS/atlr").exists()
    assert list(tmp_path.rglob("atlr.app")) == [tmp_path / "other/build/atlr.app"]
    assert not (home / "Applications").exists() and told == [f"-u {here}/build/atlr.app"]


def test_only_one_copy_runs() -> None:
    """Two would announce everything twice. Which one stays is tested in logic_tests.swift."""
    source = (APP_DIR / "main.swift").read_text()
    start = source[source.index("let app = NSApplication.shared") :]
    assert start.index("leaveToAnotherCopy()") < start.index("AppDelegate()")
    leave = source[source.index("func leaveToAnotherCopy()") :]
    leave = leave[: leave.index("\n}\n")]
    assert "runningApplications(withBundleIdentifier:" in leave and "exit(0)" in leave
    assert leave.index("--background") < leave.index("post") < leave.index("exit(0)")
    assert "self, selector: #selector(showWindowAction(_:)), name: showName" in source


def test_macos_does_not_open_it_again_at_login() -> None:
    """The login job does, without a window; "reopen windows" would open one."""
    source = (APP_DIR / "main.swift").read_text()
    start = source[source.index("func applicationDidFinishLaunching") :]
    assert "NSApp.disableRelaunchOnLogin()" in start[: start.index("\n    }\n")]


def test_swift_source_limits() -> None:
    source = (APP_DIR / "main.swift").read_text()
    assert 'URL(string: "http://127.0.0.1:8765/")' in source
    assert "com.atelier.serve" in source
    # No JavaScript run in the page and no file access from the page. The page has one way to
    # talk to the app: the "atlrTheme" message (see test_the_title_bar_follows_the_pinned_theme).
    for banned in (
        "addScriptMessageHandler",
        "evaluateJavaScript",
        "loadFileURL",
        "allowFileAccessFromFileURLs",
        "WKUserScript",
    ):
        assert banned not in source
    assert "config.activates = !background" in source
    # The crash of 2026-12-18: sourceFrame.request can be nil and bridging it traps.
    assert "sourceFrame.request" not in source.replace(
        "Never read navigationAction.sourceFrame", ""
    )
    assert 'let allowedExtensions: Set<String> = ["json", "csv", "txt", "ics"]' in source
    assert 'name = "atlr-export.json"' in source


def test_the_app_is_called_atlr_everywhere_you_read() -> None:
    source = (APP_DIR / "main.swift").read_text()
    for shown in ('"About atlr"', '"Hide atlr"', '"Quit atlr"', 'window.title = "atlr"'):
        assert shown in source
    visible = set(re.findall(r'"([^"]*Atelier[^"]*)"', source))
    assert visible <= {"AtelierMainWindow"}  # the saved window frame keeps its old key


def test_view_menu_jumps_to_each_page_with_cmd_number() -> None:
    source = (APP_DIR / "main.swift").read_text()
    # v17: the sidebar's six pages in its order with its keys (1 to 5); a page's tabs follow it,
    # indented and keyless; Settings is ⌘, in the atlr menu, where macOS keeps it
    menu = re.findall(r'\("([^"]+)", "([a-z]+)", "([0-9]?)"\)', source)
    assert menu == [
        ("Research", "research", "1"),  # D014; the page still answers to #people
        ("Starred", "starred", ""),
        ("Email list", "email", ""),
        ("To do", "todo", "2"),
        ("Applications", "applications", ""),
        ("Done", "done", ""),
        ("Opportunities", "deadlines", "3"),
        ("Status", "status", "4"),
        ("You", "you", "5"),
        ("Settings", "settings", ""),
    ]
    assert 'let tabs: Set<String> = ["starred", "email", "applications", "done"]' in source
    assert "if tabs.contains(fragment) { it.indentationLevel = 1 }" in source
    assert 'item("Settings…", #selector(showPage(_:)), ",", target: self)' in source
    assert 'settings.representedObject = "settings"' in source
    # ⌘0 is Actual Size alone again (it used to share the key with Applications)
    assert 'item("Actual Size", #selector(WKWebView.resetMagnification(_:)), "0")' in source
    assert "item(title, #selector(showPage(_:)), key, target: self)" in source
    assert "@objc func showPage(_ sender: NSMenuItem)" in source
    # The pages are fragments of the one site URL: no JavaScript bridge needed.
    assert "fragment = page" in source
    # ⌘1 belongs to Research now; the Window menu entry has no key.
    assert 'item("atlr", #selector(showWindowAction(_:)), "", target: self)' in source


def test_the_title_bar_is_part_of_the_page() -> None:
    source = (APP_DIR / "main.swift").read_text()
    # v17: one surface, the window's buttons over the sidebar
    assert (
        "styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView]"
        in source
    )
    assert "window.titlebarAppearsTransparent = true" in source
    assert "window.titleVisibility = .hidden" in source
    assert 'window.title = "atlr"' in source  # still the Window menu's and Mission Control's name
    assert 'window.setFrameAutosaveName("AtelierMainWindow")' in source
    # the page learns it is in the app from the user agent (CSP-safe, no injected script)
    assert 'config.applicationNameForUserAgent = "atlr-mac"' in source
    theme = (APP_DIR.parent.parent / "site" / "theme.js").read_text()
    assert "atlr-mac" in theme and 'classList.add("in-mac-app")' in theme


def test_a_strip_over_the_sidebar_top_moves_the_window() -> None:
    source = (APP_DIR / "main.swift").read_text()
    assert "final class DragStrip: NSView" in source
    assert "override var mouseDownCanMoveWindow: Bool { true }" in source
    assert "window.performDrag(with: event)" in source
    # a double-click follows System Settings (zoom, minimize or nothing)
    assert '"AppleActionOnDoubleClick"' in source
    assert 'case "Minimize": window.performMiniaturize(nil)' in source
    assert "default: window.performZoom(nil)" in source
    # only the sidebar's width (style.css --side-w: 224, 78 folded in the app), as tall as the
    # bar the buttons sit in, kept at the top-left as the window resizes
    assert (
        "func sidebarWidth(forWindowWidth width: CGFloat) -> CGFloat { width < 1180 ? 78 : 224 }"
        in source
    )
    assert "window.standardWindowButton(.closeButton)?.superview?.frame.height ?? 28" in source
    assert "dragStrip.autoresizingMask = [.minYMargin]" in source
    assert "func windowDidResize(_ notification: Notification) { layoutDragStrip() }" in source
    css = (APP_DIR.parent.parent / "site" / "style.css").read_text()
    assert "--side-w: 224px;" in css and "html.in-mac-app { --side-w: 78px; }" in css


def test_icon_is_ink_atlr_on_white_paper() -> None:
    source = (APP_DIR / "icon.swift").read_text()
    assert 'NSAttributedString(string: small ? "a" : "atlr"' in source
    assert "NSFont.monospacedSystemFont(ofSize: size, weight: small ? .heavy : .medium)" in source
    assert "NSColor.white.setFill()" in source  # the site's page is pure white
    assert ".foregroundColor: rgb(0x2b2b2b)" in source  # ink, never pure black
    assert "rgb(0xe3e0da).setStroke()" in source  # the site's hairline rule as the tile edge
    assert "0xfaf9f7" not in source
    assert ".kern: -4 * s" in source
    assert "while str.size().width > (small ? 640 * s : 600 * s)" in source
    assert "func inkBounds(" in source


def test_small_icons_are_one_heavy_a_in_ink() -> None:
    # At 16 and 32 px the four letters blur to grey; a single heavy "a" reads (QA round 2).
    source = (APP_DIR / "icon.swift").read_text()
    assert "let small = pixels <= 32" in source
    assert 'small ? "a" : "atlr"' in source


def test_offline_screen_retries_by_itself_with_backoff() -> None:
    """The bug of 2026-12-19: after a reboot the server's first launch failed ("Address already
    in use") and KeepAlive restarted it later; the app had given up and showed the offline
    screen, which only retried on Retry. It must keep trying and load as soon as it answers."""
    source = (APP_DIR / "main.swift").read_text()
    assert "func scheduleAutoRetry()" in source
    assert "let firstRetryDelay: TimeInterval = 1.5" in source
    assert "let maxRetryDelay: TimeInterval = 10" in source
    assert "min(retryDelay * 1.5, maxRetryDelay)" in source
    # showing the offline screen starts the loop; loading the site stops it
    show = source[source.index("private func showOffline") :]
    assert "scheduleAutoRetry()" in show[: show.index("\n    }\n")]
    finish = source[source.index("didFinish navigation") :]
    assert "stopAutoRetry()" in finish[: finish.index("\n    }\n")]
    # the Retry button stays
    assert 'NSButton(title: "Retry"' in source


def test_kickstart_is_only_the_serve_label_with_fixed_arguments() -> None:
    source = (APP_DIR / "main.swift").read_text()
    assert 'task.executableURL = URL(fileURLWithPath: "/bin/launchctl")' in source
    assert 'task.arguments = ["kickstart", "gui/\\(getuid())/\\(serveLabel)"]' in source
    assert 'let serveLabel = "com.atelier.serve"' in source
    for banned in ("/bin/sh", "/bin/zsh", "/bin/bash", '"-c"', '-k"'):
        assert banned not in source
    # the server gets ~5 s before it is kicked
    assert "let kickAfter: TimeInterval = 5" in source


def test_the_app_follows_the_system_appearance() -> None:
    """Dark mode (v9): nothing pins the app to light, and the native offline screen and the
    area behind the page use the site's paper and ink for the current appearance."""
    source = (APP_DIR / "main.swift").read_text()
    plist = _plist()
    assert "NSRequiresAquaSystemAppearance" not in plist
    # the only place the app sets an appearance is the page's own pinned-theme message
    assert source.count("NSApp.appearance = ") == 1
    assert "window.appearance" not in source
    assert "NSColor.white" not in source  # the paper is dynamic now
    # one dynamic colour per site token: light hex, dark hex (site/style.css)
    assert "let paper = siteColor(light: 0xffffff, dark: 0x21201e)" in source
    assert "let ink = siteColor(light: 0x2b2b2b, dark: 0xe8e6e3)" in source
    assert "let ink3 = siteColor(light: 0x666666, dark: 0xa8a398)" in source
    assert "NSColor(name: nil) { appearance in" in source
    # a layer's CGColor is not dynamic: it is re-read whenever the appearance changes
    assert "override func viewDidChangeEffectiveAppearance()" in source
    # behind the page WebKit uses the page's own background, which follows the ⋯ choice
    assert "underPageBackgroundColor" not in source


def test_the_title_bar_follows_the_pinned_theme() -> None:
    """The page tells the app its pinned appearance through one message handler. The handler
    takes a string, only auto / light / dark, only from the site's own main frame."""
    source = (APP_DIR / "main.swift").read_text()
    assert source.count("WKScriptMessageHandler") == 1  # the one class that implements it
    assert source.count("userContentController.add(") == 1
    assert 'let themeMessageName = "atlrTheme"' in source
    assert "config.userContentController.add(themeBridge, name: themeMessageName)" in source
    handler = source[source.index("final class ThemeBridge") :]
    handler = handler[: handler.index("\n}\n")]
    assert "message.frameInfo.isMainFrame" in handler
    assert "isSite(url)" in handler
    assert (
        'securityOrigin.host == "127.0.0.1"' in handler and "securityOrigin.port == 8765" in handler
    )
    assert "message.body as? String" in handler
    assert "PageTheme(rawValue: word)" in handler
    assert "NSApp.appearance = theme.appearance" in handler
    enum = source[source.index("enum PageTheme") :]
    enum = enum[: enum.index("\n}\n")]
    assert "case auto, light, dark" in enum  # nothing else is accepted
    assert "case .auto: return nil" in enum  # auto hands the choice back to macOS
    # the page side (site/app.js and the first-paint site/theme.js) posts only those words
    site = APP_DIR.parents[1] / "site"
    app_js = (site / "app.js").read_text()
    assert "messageHandlers.atlrTheme" in app_js and "tellApp(prefs.theme)" in app_js
    # the one other word: a mark was saved, so what is due may have changed
    assert 'if word == "saved" { return onSaved() }' in handler and 'tellApp("saved")' in app_js
    assert "themeBridge.onSaved = " in source and "notifier.check()" in source
    assert "messageHandlers.atlrTheme" in (site / "theme.js").read_text()


def test_swift_logic_tests_pass() -> None:
    """Notification schedule, sent log, quick-add parsing and the state change (Logic.swift)."""
    done = subprocess.run(
        [str(APP_DIR / "test.sh")], capture_output=True, text=True, check=False, timeout=300
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip().endswith("ok")


def test_the_menu_says_when_macos_lets_no_notification_through() -> None:
    """Without the permission no reminder ever comes, and nothing said so."""
    notifier = _all_swift()["Notifier.swift"]
    # a change in System Settings is seen within a minute, and nothing waits for the question
    assert "let lookInterval: TimeInterval = 60" in _all_swift()["Logic.swift"]
    look = notifier[notifier.index("private func look()") :]
    assert "ask = await allowed() != permission" in look[: look.index("\n    }\n")]
    ask = notifier[notifier.index("private func ask()") :]
    ask = ask[: ask.index("\n    }\n")]
    assert ask.index("Task {") < ask.index("await tell(.unanswered)")
    assert ask.index("await tell(.unanswered)") < ask.index("requestAuthorization")
    assert "requestAuthorization" not in notifier.replace(ask, "")
    source = _all_swift()["main.swift"]
    assert "self?.blockedItem.isHidden = now.words == nil" in source
    assert "x-apple.systempreferences:com.apple.Notifications-Settings.extension" in source
    # and while its server says nothing, or is older than the app
    assert "self?.silentItem.isHidden = why == nil" in source
    # and when your files could not be read (``notice``, atelier.server)
    assert "self?.damagedItem.isHidden = words.isEmpty" in source


def test_quick_add_saves_through_the_page_s_put_with_its_revision(tmp_path: Path) -> None:
    """Site.swift against a real (throwaway) server: the GET revision goes back as If-Match, the
    entry lands in ``manual`` and is starred with its date and note, and the server's own
    validation accepts it."""
    write_demo2(tmp_path / "site")
    store = TrackingStore(tmp_path / "tracking.json", backups=tmp_path / "backups")
    srv = make_server(tmp_path / "site", store, port=0)
    thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        env = {**os.environ, "ATLR_SITE_CHECK_URL": f"http://127.0.0.1:{srv.server_address[1]}/"}
        done = subprocess.run(
            [str(APP_DIR / "test.sh")],
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
            env=env,
        )
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip().endswith(
        'told true\nannounced ["First"]\nnobody: down\nanother server: old\nok'
    )
    assert json.loads((tmp_path / "reminders.json").read_text()) == {
        "summary": "daily",
        "permission": "denied",
        "login": "on",
    }
    state = store.read()
    assert state is not None
    first, second = state["manual"]
    assert (first["title"], first["url"], first["kind"]) == ("First", "https://x.edu/a", "other")
    assert second["title"] == "Second"
    record = state["items"][first["id"]]
    assert record["star"] is True
    assert (record["due"], record["note"]) == ("2027-01-31", "n1")
    assert state["items"][second["id"]]["star"] is True


def _all_swift() -> dict[str, str]:
    return {p.name: p.read_text() for p in APP_DIR.glob("*.swift") if p.name != "icon.swift"}


def test_build_compiles_every_app_source_and_links_the_new_frameworks() -> None:
    text = (APP_DIR / "build.sh").read_text()
    for name in _all_swift():
        assert f'"$HERE/{name}"' in text
    assert "-framework UserNotifications -framework Carbon" in text


def test_no_page_scripting_or_accessibility_in_any_source() -> None:
    for name, source in _all_swift().items():
        for banned in (
            "evaluateJavaScript",
            "WKUserScript",
            "loadFileURL",
            "AXIsProcessTrusted",
            "CGEventTap",
            "CGEvent.tapCreate",
        ):
            assert banned not in source, (name, banned)


def test_the_global_shortcut_is_control_option_space_via_carbon() -> None:
    source = _all_swift()["QuickAdd.swift"]
    assert "RegisterEventHotKey(UInt32(kVK_Space), UInt32(controlKey | optionKey)" in source
    assert "override func cancelOperation" in source  # Escape closes the panel
    assert 'addButton.keyEquivalent = "\\r"' in source  # Return adds
    assert "panel.hidesOnDeactivate = false" in source
    assert "toggle()" in source


def test_panel_only_opens_from_the_shortcut_or_the_menu() -> None:
    source = _all_swift()["main.swift"]
    assert source.count("quickAdd.toggle()") == 2  # the shortcut and the menu item
    assert 'CommandLine.arguments.contains("--background")' in source
    assert "windowWillClose" in source and "setActivationPolicy(.accessory)" in source


def test_notifications_follow_the_schedule_and_open_the_item() -> None:
    logic = _all_swift()["Logic.swift"]
    assert "let leadDays = [7, 2, 0]" in logic
    assert "let notifyHour = 9" in logic
    assert "let atMost = 3" in logic
    notifier = _all_swift()["Notifier.swift"]
    # the test of the real Mac uses the same two ways and the same log (logic_tests.swift)
    test = notifier[notifier.index("private func test()") :]
    test = test[: test.index("\n    }\n")]
    assert "await give(first, trigger: nil)" in test and "given: await schedule(second)" in test
    assert (
        "{ await test() }\n            await checkSoon(after: 3)" in notifier
    )  # no check in between
    # nothing is planned or said without the permission
    assert notifier.index("guard mayTalk else {") < notifier.index("log = await carryOut(")
    # the server is asked in the same pass before anything is said
    assert notifier.index("await api.announcements()") < notifier.index("log = await carryOut(")
    # what macOS refused is not recorded as sent (``carryOut`` in Logic.swift, tested there)
    assert "current().add(request) } catch { return false }" in notifier
    assert "UNNotificationDefaultActionIdentifier" in notifier
    # what is due is the server's to say: the app reads neither the programs nor the marks
    for source in (logic, notifier, _all_swift()["Site.swift"]):
        assert "data.json" not in source and "former_ids" not in source
    # the page reads the addresses that the server writes (atelier.reminders, site/app.js)
    site = (APP_DIR.parent.parent / "site" / "app.js").read_text()
    assert "/^#item=(.+)$/" in site
