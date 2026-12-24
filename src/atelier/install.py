"""``atelier install`` / ``uninstall``: launchd user agents and a Desktop shortcut.

Files written (all under the user's HOME, plus the repo's ``local/logs/``):

* ``~/Library/LaunchAgents/com.atelier.serve.plist``: keeps ``atelier serve`` running from login
  (127.0.0.1 only).
* ``~/Library/LaunchAgents/com.atelier.refresh.plist``: runs ``atelier run --no-open --if-due``
  every day (a full run when 14 days have passed, otherwise a light refresh).
* ``~/Desktop/Research Atelier.webloc``: opens ``http://127.0.0.1:<port>/``.

The plists are filled from ``scripts/*.plist.template`` with absolute paths for ``uv``, the repo
and ``claude`` (launchd jobs get a minimal PATH), values XML-escaped. Each agent is (re)loaded
with ``launchctl bootout`` then ``bootstrap`` in the ``gui/<uid>`` domain. Every action is
printed. ``uninstall`` unloads both agents, and the Mac app's own that opens it at login, and removes
only files that are ours (our label in the plist, a loopback URL in the shortcut).
"""

import os
import plistlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from atelier.reminders import APP_LABEL
from atelier.server import DEFAULT_PORT

SERVE_LABEL = "com.atelier.serve"
REFRESH_LABEL = "com.atelier.refresh"
LABELS = (REFRESH_LABEL, SERVE_LABEL)
SHORTCUT_NAME = "Research Atelier.webloc"
SYSTEM_PATH = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")
_PLACEHOLDER = re.compile(r"\{\{([A-Z]+)\}\}")

Launchctl = Callable[[list[str]], int]


@dataclass(frozen=True)
class InstallConfig:
    repo: Path
    uv: Path
    claude: Path
    home: Path
    port: int = DEFAULT_PORT
    hour: int = 9
    minute: int = 0


def render(template: str, values: dict[str, str]) -> str:
    """Replace each ``{{NAME}}`` with its XML-escaped value (KeyError for an unknown name)."""
    return _PLACEHOLDER.sub(lambda m: escape(values[m.group(1)]), template)


def search_path(config: InstallConfig) -> str:
    """PATH for the jobs: the folders of claude and uv first (claude may need its own
    interpreter next to it), then the usual system folders."""
    dirs = [str(config.claude.parent), str(config.uv.parent), *SYSTEM_PATH]
    return ":".join(dict.fromkeys(dirs))


def agents_folder(home: Path) -> Path:
    return home / "Library" / "LaunchAgents"


def _shortcut(home: Path) -> Path:
    return home / "Desktop" / SHORTCUT_NAME


def _url(port: int) -> str:
    return f"http://127.0.0.1:{port}/"


def planned_files(config: InstallConfig) -> list[tuple[Path, bytes]]:
    values = {
        "UV": str(config.uv),
        "REPO": str(config.repo),
        "CLAUDE": str(config.claude),
        "PATH": search_path(config),
        "PORT": str(config.port),
        "HOUR": str(config.hour),
        "MINUTE": f"{config.minute:02d}",
    }
    files: list[tuple[Path, bytes]] = []
    for label in LABELS:
        template = (config.repo / "scripts" / f"{label}.plist.template").read_text("utf-8")
        files.append(
            (agents_folder(config.home) / f"{label}.plist", render(template, values).encode())
        )
    files.append((_shortcut(config.home), plistlib.dumps({"URL": _url(config.port)})))
    return files


def install(config: InstallConfig, *, launchctl: Launchctl | None, uid: int) -> int:
    """Write the agents and the shortcut, then load the agents (unless ``launchctl`` is None).
    Returns 0, or 1 when an agent could not be loaded."""
    (config.repo / "local" / "logs").mkdir(parents=True, exist_ok=True)
    for path, content in planned_files(config):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_bytes(content)
        os.replace(tmp, path)
        print(f"wrote {path}")
    status = 0
    for label in LABELS:
        plist = agents_folder(config.home) / f"{label}.plist"
        if launchctl is None:
            print(f"not loaded {label} (load it with: launchctl bootstrap gui/{uid} {plist})")
            continue
        launchctl(["bootout", f"gui/{uid}/{label}"])  # not loaded yet is fine
        if launchctl(["bootstrap", f"gui/{uid}", str(plist)]) == 0:
            print(f"loaded {label}")
        else:
            print(f"could not load {label}; try: launchctl bootstrap gui/{uid} {plist}")
            status = 1
    print(f"open the site at {_url(config.port)} (Desktop shortcut: {SHORTCUT_NAME})")
    return status


def _plist(path: Path) -> dict[str, object] | None:
    try:
        data = plistlib.loads(path.read_bytes())
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None
    return data if isinstance(data, dict) else None


def uninstall(home: Path, *, launchctl: Launchctl | None, uid: int) -> int:
    """Unload the agents and remove the files that ``install`` and the Mac app wrote (only if they are
    ours)."""
    removed = 0
    for label in (*LABELS, APP_LABEL):
        if launchctl is not None:
            launchctl(["bootout", f"gui/{uid}/{label}"])
            print(f"unloaded {label} (if it was loaded)")
        path = agents_folder(home) / f"{label}.plist"
        if not path.exists():
            continue
        data = _plist(path)
        if data is None or data.get("Label") != label:
            print(f"left in place {path} (not written by atelier)")
            continue
        path.unlink()
        removed += 1
        print(f"removed {path}")
    shortcut = _shortcut(home)
    if shortcut.exists():
        data = _plist(shortcut)
        url = data.get("URL") if data is not None else None
        if isinstance(url, str) and url.startswith("http://127.0.0.1:"):
            shortcut.unlink()
            removed += 1
            print(f"removed {shortcut}")
        else:
            print(f"left in place {shortcut} (not written by atelier)")
    if not removed:
        print("nothing to remove")
    return 0
