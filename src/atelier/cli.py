"""The ``atelier`` command: run the pipeline, serve the site, backfill profiles, dismiss items,
check coverage, and install the background jobs.

    atelier run [--no-ai] [--no-open] [--if-due] [--light] [--profile-budget N] [--dry-run]
                [--browser | --no-browser]
    atelier browser-login SITE
    atelier unblock [--list] [--json]
    atelier ingest [DIR] [--json]
    atelier serve [--port N] [--no-ai] [--claude PATH]
    atelier calendar (--write PATH [--port N] | --gcal-plan | --gcal-record APPLIED.json)
    atelier profile [--budget N]
    atelier facts [--budget N]
    atelier export [--format csv|json] [--out DIR] [--view NAME] [--interests FILE]
                   [--with-contacts] [--with-mine]
    atelier labcrawl [--budget N] [--workers N] [--max-age DAYS] [--force] [--no-ai]
    atelier labcrawl --import FILE [FILE...]
    atelier dismiss [--undo] ID
    atelier check [--known PATH]
    atelier install [--port N] [--hour H] [--minute M] [--uv PATH] [--claude PATH] [--no-load]
    atelier uninstall [--no-load]

Paths default to the repository layout (``--root``); ``--sources``, ``--profile``,
``--state`` and ``--site`` override single files. Everything that touches the outside world
(HTTP clients, the AI runner, the browser, launchctl, HOME, the server loop) comes from
``Hooks`` so tests replace it with fakes.
"""

import argparse
import json
import logging
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from functools import partial
from pathlib import Path
from typing import Any, TextIO

import httpx

from atelier.apply_kits import list_kits
from atelier.calendar_feed import CALENDAR_PATH
from atelier.check import check_items, load_known
from atelier.collectors.browser import (
    CONFIG_FILE,
    PROFILE_DIR,
    BrowserStep,
    browser_login,
    browser_step,
    health_line,
    load_browser_config,
    load_queue,
    queue_listing,
    registry_urls,
    unblock,
)
from atelier.collectors.discovery import Runner, default_runner
from atelier.collectors.fetch import USER_AGENT, Fetcher
from atelier.collectors.fetch import make_client as page_client
from atelier.collectors.openalex import load_api_key
from atelier.collectors.openalex import make_client as openalex_client
from atelier.collectors.public import APPROVALS_FILE, load_sources
from atelier.collectors.reporter import make_client as reporter_client
from atelier.collectors.saved import IngestSummary, ingest
from atelier.confirm import CALL_TIMEOUT
from atelier.confirm import DEFAULT_BUDGET as CONFIRM_BUDGET
from atelier.confirm import DEFAULT_MAX_AGE as CONFIRM_MAX_AGE
from atelier.confirm import DEFAULT_MINUTES as CONFIRM_MINUTES
from atelier.confirm import DEFAULT_WEB_BUDGET as CONFIRM_WEB_BUDGET
from atelier.datadir import demo_notice, resolve_data
from atelier.enrich.thin import enrich_thin
from atelier.enrich.thin import load_cache as load_thin
from atelier.enrich.thin import save_cache as save_thin
from atelier.export import EXPORT_FOLDER, FORMS, export, saved_marks
from atelier.fields import load_fields
from atelier.fit import load_fit
from atelier.gcal_plan import build_plan, read_ledger, record_applied
from atelier.inbox import Inbox
from atelier.install import InstallConfig, Launchctl, agents_folder, install, uninstall
from atelier.links import make_link_client
from atelier.me.areas import FILE_NAME
from atelier.me.evidence import select_people, stale_ids
from atelier.me.ratings import Busy, keep_damaged
from atelier.me.service import (
    DAY_LIMIT,
    DEFAULT_CALIBRATE,
    DEFAULT_WORKERS,
    MeError,
    RunnerFor,
)
from atelier.me.suggest import SuggestError
from atelier.me.wiring import build_service
from atelier.meaning_search import MeaningSearch
from atelier.model_config import (
    MODEL_ALIASES,
    MODELS_FILE,
    Models,
    is_model_name,
    load_models,
)
from atelier.models import Status
from atelier.netguard import pinned_transport
from atelier.normalize import apply_status
from atelier.pipeline import (
    ROOT,
    CachingTransport,
    Env,
    GuardedRunner,
    LockBusy,
    Paths,
    is_due,
    load_last_run,
    regenerate_site,
    run_confirm,
    run_contacts,
    run_facts,
    run_full,
    run_import_directory,
    run_import_labs,
    run_import_research,
    run_labcrawl,
    run_light,
    run_lock,
    run_one_liners,
    run_profiles,
    unreadable_report,
)
from atelier.program_facts import facts_schema
from atelier.reach_import import GAZETTEER, Gazetteer, import_file
from atelier.refresh_health import (
    REFRESH_FILE,
    RunTracker,
    last_good_start,
    notify_once,
    osascript_notify,
    summarize,
    tracked_run,
)
from atelier.server import (
    DEFAULT_PORT,
    AtelierServer,
    TrackingStore,
    feed_text,
    make_server,
    program_list,
    readable_state,
)
from atelier.smart_filters import EXPAND_TIMEOUT, SmartFilters
from atelier.state import atomic_write_bytes, load_dismissed, load_state, save_dismissed, save_state
from atelier.tls import ssl_context
from atelier.views import FILE_NAME as VIEWS_FILE
from atelier.views import load_views
from atelier.web_fallback import WEB_TIMEOUT

_ID = re.compile(r"[0-9a-f]{16}")
# Commands that go on with the built-in models when local/models.toml is broken.
KEEP_RUNNING = ("run", "serve")
REFRESH_PROGRAMS = DAY_LIMIT  # programs the refreshes of one day ask about; the rest wait


# ---- real implementations of the hooks ----------------------------------------------------


def real_env(args: argparse.Namespace) -> Env:
    """Real HTTP clients (generic User-Agent, TLS with the bundled intermediates; page GETs
    cached for the run; a separate link-check client; OpenAlex with the optional API key from
    ``OPENALEX_API_KEY`` or ``local/openalex_key``) and the sandboxed
    ``claude`` runner (absolute path from ``--claude`` or PATH), unless ``--no-ai``. The tools
    of a call are those of its step (``discovery.STEP_TOOLS``), never set here."""
    runner = None
    if not getattr(args, "no_ai", False):
        executable = getattr(args, "claude", None) or shutil.which("claude") or "claude"
        extra: dict[str, Any] = {}
        if getattr(args, "model", None):
            extra["model"] = args.model
        if getattr(args, "ai_timeout", None):
            extra["timeout"] = args.ai_timeout
        runner = partial(default_runner, executable=executable, **extra)
    # One-liners get their own runner on the one_liners model, in every command.
    lines_model = getattr(args, "one_liner_model", None) if runner is not None else None
    lines_runner = None
    if lines_model is not None:
        lines_runner = partial(default_runner, executable=executable, model=lines_model)
    web_runner = None
    if runner is not None and getattr(args, "web", False):
        web_runner = partial(
            default_runner,
            executable=getattr(args, "claude", None) or shutil.which("claude") or "claude",
            model=args.web_model,
            timeout=WEB_TIMEOUT,
        )
    client = httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=30.0,
        follow_redirects=True,
        transport=CachingTransport(pinned_transport(verify=ssl_context())),
    )
    now = datetime.now().astimezone()
    warnings: list[str] = []
    root = Path(getattr(args, "root", None) or ROOT)
    key_path = Paths.under(root).openalex_key
    key = load_api_key(key_path, warnings=warnings)
    warnings += getattr(args, "config_warnings", [])
    for warning in warnings:
        print(f"atelier: {warning}", file=sys.stderr)
    return Env(
        today=now.date(),
        now=now,
        client=client,
        openalex=openalex_client(key),
        reporter=reporter_client(),
        runner=runner,
        links=make_link_client(),
        openalex_keyed=key is not None,
        setup_warnings=warnings,
        browser=_browser(args, root),
        fresh_client=page_client,
        web_runner=web_runner,
        one_liner_runner=lines_runner,
        one_liner_model=lines_model,
    )


def _browser(args: argparse.Namespace, root: Path) -> BrowserStep | None:
    """The browser step when ``local/browser.toml`` enables it (or ``--browser``), unless
    ``--no-browser`` (only full runs use it)."""
    choice = getattr(args, "browser", None)
    if choice is False:
        return None
    config = load_browser_config(root / CONFIG_FILE)
    if choice:
        config = replace(config, enabled=True)
    return browser_step(config, root) if config.enabled else None


def run_launchctl(args: list[str]) -> int:
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, check=False).returncode


def serve_until_interrupted(srv: AtelierServer) -> None:
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def server_running(port: int) -> bool:
    """True when something listens on 127.0.0.1:``port`` (the local server, normally)."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


@dataclass
class Hooks:
    make_env: Callable[[argparse.Namespace], Env] = real_env
    opener: Callable[[str], object] = field(default=lambda url: _open_browser(url))
    launchctl: Launchctl = run_launchctl
    home: Path = field(default_factory=Path.home)
    uid: int = field(default_factory=os.getuid)
    which: Callable[[str], str | None] = shutil.which
    serve: Callable[[AtelierServer], None] = serve_until_interrupted
    server_running: Callable[[int], bool] = server_running
    browser_login: Callable[[str, Path], int] = field(
        default=lambda site, profile: browser_login(site, profile)
    )
    notify: Callable[[str, str], None] = osascript_notify
    runner_factory: Callable[[str, str], Runner] = field(
        default=lambda exe, model: partial(default_runner, executable=exe, model=model)
    )
    unblock: Callable[[Path, Path], dict[str, int]] = field(
        default=lambda root, registry: unblock(root, load_sources(registry), today=date.today())
    )


def _open_browser(url: str) -> bool:
    import webbrowser

    return webbrowser.open(url)


# ---- helpers ---------------------------------------------------------------------------------


def _err(message: str) -> int:
    print(f"atelier: {message}", file=sys.stderr)
    return 1


def _paths(args: argparse.Namespace) -> Paths:
    data = resolve_data(Path(args.root))
    if (notice := demo_notice(data)) is not None:
        print(f"atelier: {notice}", file=sys.stderr)
    paths = Paths.under(Path(args.root), data=data.path)
    overrides = {
        name: Path(value)
        for name in ("sources", "profile", "state", "site")
        if (value := getattr(args, name)) is not None
    }
    return replace(paths, **overrides)


def _env(args: argparse.Namespace, hooks: Hooks) -> Env:
    env = hooks.make_env(args)
    env.log = lambda step: print(f"step: {step}", flush=True)
    return env


def _today_now() -> tuple[date, datetime]:
    now = datetime.now().astimezone()
    return now.date(), now


# ---- commands --------------------------------------------------------------------------------


def _offline(request: httpx.Request) -> httpx.Response:
    """The dry run's whole internet: OpenAlex answers with no works, everything else 404."""
    if request.url.host == "api.openalex.org" and request.url.path == "/works":
        return httpx.Response(200, json={"meta": {"count": 0, "next_cursor": None}, "results": []})
    return httpx.Response(404, text="offline dry run")


def _copy_registry(sources: Path, target: Path) -> None:
    """Copy the registry to ``target`` with the files it reads beside it: ``approvals.toml``
    (robots_override is refused without it) and each manual roster, at the same relative path."""
    shutil.copyfile(sources, target)
    approvals = sources.parent / APPROVALS_FILE
    if approvals.is_file():
        shutil.copyfile(approvals, target.parent / APPROVALS_FILE)
    base = sources.resolve().parent
    for source in load_sources(sources):
        if source.roster is not None and source.roster.is_file():
            copy = target.parent / source.roster.relative_to(base)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source.roster, copy)


def _dry_run(paths: Paths) -> int:
    """Wire the full pipeline with fakes in a temporary folder and print the step order."""
    today, now = _today_now()
    with tempfile.TemporaryDirectory(prefix="atelier-dry-run-") as tmp:
        fake = Paths.under(Path(tmp), data=Path(tmp))
        fake.profile.parent.mkdir(parents=True)
        _copy_registry(paths.sources, fake.sources)
        shutil.copyfile(ROOT / "profile.example.toml", fake.profile)
        transport = httpx.MockTransport(_offline)
        headers = {"User-Agent": USER_AGENT}
        env = Env(
            today=today,
            now=now,
            client=httpx.Client(transport=transport, headers=headers),
            openalex=httpx.Client(transport=transport, headers=headers),
            runner=lambda _prompt, **_options: "[]",
            delay=0.0,
            sleep=lambda _s: None,
            log=lambda step: print(f"  step: {step}"),
        )
        print("dry run: full pipeline with an offline fake web and a fake AI runner")
        run_full(fake, env)
        items = load_state(fake.state, today=today, warnings=[])
        last = load_last_run(fake.last_run, today=today, warnings=[])
        failed = last.failed if last else []
        print(f"dry run done: {len(items)} items, {len(failed)} failed sources (expected offline)")
        print(
            "nothing was fetched, no AI was called, and nothing was written outside a temp folder"
        )
    return 0


def _open_site(index: Path, port: int, hooks: Hooks) -> None:
    url = f"http://127.0.0.1:{port}/" if hooks.server_running(port) else index.resolve().as_uri()
    hooks.opener(url)
    print(f"opened {url}")


def _refresh_path(paths: Paths) -> Path:
    return paths.tracking.parent / REFRESH_FILE


def _now() -> datetime:
    return datetime.now().astimezone()


def _run_counts(paths: Paths, tracker: RunTracker, today: date) -> None:
    last = load_last_run(paths.last_run, today=today, warnings=[])
    tracker.sources_failed = len(last.failed) if last else 0
    allowed = registry_urls(paths.sources, contacts=paths.contacts)
    tracker.needs_human = len(load_queue(paths.needs_human, allowed))


def _rate_new_programs(args: argparse.Namespace, hooks: Hooks) -> None:
    """The refresh's last step while ``[worth] on = true`` (the choice made on the page stays in
    that browser, so it is not known here): the rating and the facts of the programs that are new
    or changed, in the call that rates them (``atlr me rate``), at most ``REFRESH_PROGRAMS`` a day.
    It runs after the refresh let go of the run lock, which each save takes for itself. A failure
    costs nothing: such a program stays shown, and the next refresh asks again."""
    paths = _paths(args)
    try:
        wanted = not args.no_ai and paths.fit.exists() and load_fit(paths.fit).worth.on
    except (OSError, ValueError):  # the run's failed step "Fit tiers" already
        return
    if not wanted:
        return
    print("step: rate new programs", flush=True)
    service = build_service(paths, _me_runner_for(args, hooks), models=args.models)
    try:
        text = service.rate_now(
            new_programs=True,
            limit=REFRESH_PROGRAMS,
            log=lambda line: print(line, flush=True),
        )
    except (Busy, MeError, ValueError, OSError) as exc:
        text = f"not rated: {exc}"
    print(f"new programs: {text}")


def _learn_order(args: argparse.Namespace, hooks: Hooks) -> None:
    """After the ratings, while ``[learn] on = true``: the order of labs of equal fit from your
    marks (``atelier.me.learn``), one model call a day at most. A failure costs nothing: the order
    stays as it is."""
    paths = _paths(args)
    try:
        wanted = not args.no_ai and paths.fit.exists() and load_fit(paths.fit).learn.on
    except (OSError, ValueError):  # the run's failed step "Fit tiers" already
        return
    if not wanted:
        return
    print("step: learn from your marks", flush=True)
    service = build_service(paths, _me_runner_for(args, hooks), models=args.models)
    try:
        text = service.learn_now(paths.site / "data.json", readable_state(paths.tracking))
    except (Busy, MeError, ValueError, OSError) as exc:
        text = f"nothing learned: {exc}"
    except Exception as exc:  # noqa: BLE001 - this last step must not fail the refresh
        text = f"nothing learned: {type(exc).__name__}"
    print(f"your marks: {text}")


def _demo_profile(args: argparse.Namespace, profile: Path) -> None:
    """A fresh clone on the demo data starts from the example profile; one that is there is yours."""
    if resolve_data(Path(args.root)).kind == "demo" and not profile.exists():
        profile.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "profile.example.toml", profile)
        print(f"atelier: {profile} is a copy of profile.example.toml; edit it", file=sys.stderr)


def cmd_run(args: argparse.Namespace, hooks: Hooks) -> int:
    paths = _paths(args)
    if args.dry_run:
        return _dry_run(paths)
    if args.profile is None:
        _demo_profile(args, paths.profile)
    health = _refresh_path(paths)
    try:
        with run_lock(paths.lock):
            notify_once(health, _now(), hooks.notify)  # a stale or interrupted last run
            with tracked_run(health, _now, hooks.notify) as tracker:
                env = _env(args, hooks)
                log = env.log
                tracker.problems = env.problems

                def logged(step: str) -> None:
                    tracker.set_step(step)
                    log(step)

                env.log = logged
                damaged = keep_damaged(paths.me / "ratings.json", _now())
                if damaged:  # never written over; nothing is rated on top of what is missing
                    print(damaged)
                    env.setup_warnings.append(damaged)
                try:
                    light = args.light
                    if args.if_due and not light:
                        last = load_last_run(paths.last_run, today=env.today, warnings=[])
                        light = not is_due(last, env.today)
                        if light:
                            print("full run not due yet (every 14 days); doing a light refresh")
                    if light:
                        index = run_light(paths, env)
                    else:
                        index = run_full(paths, env, profile_budget=args.profile_budget)
                    _run_counts(paths, tracker, env.today)
                finally:
                    env.client.close()
                    env.openalex.close()
    except LockBusy as exc:
        return _err(f"skipped: {exc}")
    except FileNotFoundError as exc:
        return _err(f"{exc}. Copy profile.example.toml to local/profile.toml and edit it.")
    except ValueError as exc:
        return _err(str(exc))
    print(f"site written: {index}")
    if not damaged:
        _rate_new_programs(args, hooks)
    _learn_order(args, hooks)
    paths = _paths(args)
    feed = health_line(paths.needs_human, registry_urls(paths.sources, contacts=paths.contacts))
    if feed:
        print(f"feed health: {feed}")
    if not args.no_open:
        _open_site(index, args.port, hooks)
    # last, when everything else is saved: a wrong entry is never quiet
    for problem in env.problems:
        _err(_red(f"problem: {problem.line()}", sys.stderr))
    return 1 if env.problems else 0


def _red(text: str, stream: TextIO) -> str:
    """``text`` in red on a terminal, plain in a log or a pipe."""
    return f"\033[31m{text}\033[0m" if stream.isatty() else text


def cmd_health(args: argparse.Namespace, hooks: Hooks) -> int:
    """Print what the last refresh could not use (first, in red), then the refresh health line;
    ``--notify`` also sends the macOS notification when the last refresh failed, is stale or left
    something out (once per problem). Exit 1 when it is not healthy."""
    path = _refresh_path(_paths(args))
    now = _now()
    summary = summarize(path, now)
    for line in summary["problems"]:
        print(_red(f"problem: {line}", sys.stdout))
    print(summary["text"])
    if args.notify:
        notify_once(path, now, hooks.notify)
    return 1 if summary["problems"] or summary["state"] in ("failed", "stale") else 0


def cmd_profile(args: argparse.Namespace, hooks: Hooks) -> int:
    paths = _paths(args)
    try:
        with run_lock(paths.lock):
            if not paths.state.exists():
                return _err("no results yet; run `atelier run` first")
            env = _env(args, hooks)
            try:
                index = run_profiles(paths, env, budget=args.budget)
            finally:
                env.client.close()
                env.openalex.close()
    except LockBusy as exc:
        return _err(f"skipped: {exc}")
    print(f"site written: {index}")
    return 0


def cmd_one_liners(args: argparse.Namespace, hooks: Hooks) -> int:
    paths = _paths(args)
    try:
        if not paths.state.exists():
            return _err("no results yet; run `atelier run` first")
        env = _env(args, hooks)
        try:
            index = run_one_liners(
                paths, env, thin_min_works=args.thin_min_works, chunk=args.chunk, limit=args.limit
            )
        finally:
            env.client.close()
            env.openalex.close()
    except LockBusy as exc:
        return _err(f"skipped: {exc}")
    except ValueError as exc:
        return _err(str(exc))
    print(f"site written: {index}" if index else "nothing to write")
    return 0


def cmd_labcrawl(args: argparse.Namespace, hooks: Hooks) -> int:
    paths = _paths(args)
    try:
        with run_lock(paths.lock, holder="labcrawl"):
            if not paths.state.exists():
                return _err("no results yet; run `atelier run` first")
            env = _env(args, hooks)
            try:
                if args.import_files:
                    index, report = run_import_labs(
                        paths, env, [Path(f) for f in args.import_files]
                    )
                    print("\n".join(report.summary()))
                    print("next: `atelier labcrawl` reads the new lab links")
                else:
                    index = run_labcrawl(
                        paths,
                        env,
                        budget=args.budget,
                        workers=args.workers,
                        max_age_days=args.max_age,
                        force=args.force,
                    )
            finally:
                env.client.close()
                env.openalex.close()
    except LockBusy as exc:
        return _err(f"skipped: {exc}")
    except (ValueError, OSError) as exc:
        return _err(str(exc))
    print(f"site written: {index}")
    return 0


def cmd_confirm(args: argparse.Namespace, hooks: Hooks) -> int:
    """Re-read each program's own page to confirm deadlines and who can apply, then rewrite
    the site (no other collection)."""
    paths = _paths(args)
    try:
        if not paths.state.exists():
            return _err("no results yet; run `atelier run` first")
        if args.unreadable and (args.verified or args.import_research):
            return _err("--unreadable cannot be combined with --import-research or --verified")
        if args.unreadable:
            prompt, count = unreadable_report(paths, _today_now()[0])
            print(prompt or "no unreadable programs: every page was read", end="\n" * (not prompt))
            if count:
                print(
                    f"# {count} unreadable; paste the prompt above into a deep-research run, save "
                    "its TOML answer and run `atelier confirm --import-research FILE`",
                    file=sys.stderr,
                )
            return 0
        if args.verified and not args.import_research:
            return _err("--verified needs --import-research FILE")
        env = _env(args, hooks)
        try:
            if args.import_research:
                index, added = run_import_research(
                    paths, env, Path(args.import_research), verified=args.verified
                )
                kind = " verified" if args.verified else ""
                print(f"deep research: {added}{kind} readings imported")
            else:
                index = run_confirm(
                    paths,
                    env,
                    budget=args.budget,
                    max_age=args.max_age,
                    only=args.only,
                    minutes=args.minutes,
                    web_budget=args.web_budget,
                )
        finally:
            env.client.close()
            env.openalex.close()
    except LockBusy as exc:
        return _err(f"skipped: {exc}")
    except (ValueError, OSError) as exc:
        return _err(str(exc))
    print(f"site written: {index}")
    return 0


def cmd_contacts(args: argparse.Namespace, hooks: Hooks) -> int:
    """Read profile pages for emails and lab links and mark research activity, then rewrite
    the site (no other collection)."""
    paths = _paths(args)
    try:
        with run_lock(paths.lock):
            if not paths.state.exists():
                return _err("no results yet; run `atelier run` first")
            env = _env(args, hooks)
            try:
                index = run_contacts(paths, env, budget=args.budget)
            finally:
                env.client.close()
                env.openalex.close()
    except LockBusy as exc:
        return _err(f"skipped: {exc}")
    except ValueError as exc:
        return _err(str(exc))
    print(f"site written: {index}")
    return 0


def cmd_facts(args: argparse.Namespace, hooks: Hooks) -> int:
    """Look up dated recent work, citations and grants for the saved people (those you marked
    first), then rewrite the site."""
    paths = _paths(args)
    try:
        with run_lock(paths.lock):
            if not paths.state.exists():
                return _err("no results yet; run `atelier run` first")
            env = _env(args, hooks)
            env.note = lambda line: print(line, flush=True)
            try:
                index = run_facts(paths, env, budget=args.budget)
            finally:
                env.client.close()
                env.openalex.close()
    except LockBusy as exc:
        return _err(f"skipped: {exc}")
    except ValueError as exc:
        return _err(str(exc))
    print(f"site written: {index}")
    return 0


def cmd_export(args: argparse.Namespace, hooks: Hooks) -> int:
    """Write the facts of the last build for another project (``atelier.export``): no rating,
    star or note unless asked for."""
    del hooks
    paths = _paths(args)
    warnings: list[str] = []
    try:
        payload = json.loads((paths.site / "data.json").read_text(encoding="utf-8"))
        views = load_views(paths.profile.with_name(VIEWS_FILE), load_fields(), warnings=warnings)
        payload["views"] = views
        if args.with_mine:
            payload["marks"] = saved_marks(paths.tracking)
        files = export(
            payload,
            Path(args.out) if args.out else Path(args.root) / EXPORT_FOLDER,
            form=args.format,
            view=args.view,
            interests=Path(args.interests) if args.interests else None,
            with_contacts=args.with_contacts,
            with_mine=args.with_mine,
        )
    except FileNotFoundError as exc:
        return _err(
            f"{exc.filename} is missing" + ("" if args.interests else "; run `atelier run`")
        )
    except (OSError, ValueError) as exc:
        return _err(str(exc))
    for warning in warnings:
        print(f"atelier: warning: {warning}", file=sys.stderr)
    for file in files:
        print(file)
    return 0


def cmd_dismiss(args: argparse.Namespace, hooks: Hooks) -> int:
    del hooks
    if not _ID.fullmatch(args.id):
        return _err("an item id is 16 hexadecimal characters (copy it from the site)")
    paths = _paths(args)
    today, now = _today_now()
    warnings: list[str] = []
    ids = load_dismissed(paths.dismissed, today=today, warnings=warnings)
    for w in warnings:
        print(f"atelier: {w}", file=sys.stderr)
    if args.undo:
        ids.discard(args.id)
    else:
        ids.add(args.id)
    save_dismissed(paths.dismissed, ids)
    verb = "restored" if args.undo else "dismissed"
    try:
        with run_lock(paths.lock):
            items = load_state(paths.state, today=today, warnings=[])
            match = next((i for i in items if i.id == args.id), None)
            if match is None:
                print(f"{verb} {args.id} (not in the current state; applies to future runs)")
                return 0
            status = Status.ACTIVE if args.undo else Status.DISMISSED
            items = apply_status(
                [replace(i, status=status) if i.id == args.id else i for i in items], today
            )
            save_state(paths.state, items)
            regenerate_site(paths, items, [], today=today, now=now)
    except LockBusy:
        print(f"{verb} {args.id}; a run is in progress, so the site updates on the next run")
        return 0
    print(f"{verb} {args.id}: {match.title}")
    return 0


def _git_ignores(path: Path, code: Path) -> bool:
    """False only when the checkout at ``code`` (this public repo) would commit ``path``:
    ``git check-ignore`` exits 1. A path outside it (128), or no checkout or no git, leaks
    nothing from it. A private repo nested inside and ignored by it stays free to track the
    file."""
    try:
        done = subprocess.run(
            ["git", "check-ignore", "-q", "--", str(path.absolute())],
            cwd=code,
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:  # pragma: no cover - git is part of the toolchain
        return True
    return done.returncode != 1


def cmd_reach_import(args: argparse.Namespace, hooks: Hooks) -> int:
    """``atlr reach import READINGS``: geocode the getting-there readings into the private
    ``reach.jsonl`` (``atelier.reach_import``)."""
    del hooks
    paths = _paths(args)
    src = Path(args.source)
    gaz_path = Path(args.gazetteer) if args.gazetteer else paths.profile.with_name(GAZETTEER)
    out = Path(args.out) if args.out else paths.reach_rows
    if not _git_ignores(out, Path(args.root)):
        return _err(
            f"reach import: {out} is inside this git checkout and not ignored by git; the "
            "readings are private, so add its folder to .gitignore (or pass --out elsewhere)"
        )
    try:
        gaz = Gazetteer.from_json(gaz_path)
        read_on = date.fromtimestamp(src.stat().st_mtime).isoformat()
        counts = import_file(src, gaz, out, read_on)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        return _err(f"reach import: {type(exc).__name__}: {exc}")
    print(
        f"imported {counts['rows']} readings to {out}: {counts['located']} with a located place, "
        f"{counts['unlocated']} places not found"
    )
    print("the next refresh (atlr run --light) puts them on the site")
    return 0


def cmd_directory_import(args: argparse.Namespace, hooks: Hooks) -> int:
    """``atlr directory import SURVEY``: fold the survey of every department into the private
    ``directory.json`` and rewrite the site (``atelier.directory_import``)."""
    paths = _paths(args)
    if not _git_ignores(paths.directory, Path(args.root)):
        return _err(f"directory import: {paths.directory} is private and not ignored by git")
    try:
        with run_lock(paths.lock, holder="directory import"):
            if not paths.state.exists():
                return _err("no results yet; run `atelier run` first")
            env = _env(args, hooks)
            try:
                index, report, found = run_import_directory(
                    paths, env, Path(args.survey), [Path(f) for f in args.art]
                )
            finally:
                env.client.close()
                env.openalex.close()
    except LockBusy as exc:
        return _err(f"skipped: {exc}")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        return _err(f"directory import: {type(exc).__name__}: {exc}")
    print("\n".join(report.summary(len(found.labs), len(found.people))))
    print(f"site written: {index}")
    return 0


def cmd_check(args: argparse.Namespace, hooks: Hooks) -> int:
    del hooks
    paths = _paths(args)
    known_path = Path(args.known) if args.known else paths.known
    if not paths.state.exists():
        return _err("no results yet; run `atelier run` first")
    try:
        entries = load_known(known_path)
    except (FileNotFoundError, ValueError) as exc:
        return _err(str(exc))
    today, _ = _today_now()
    items = load_state(paths.state, today=today, warnings=[])
    if not entries:
        print(f"{known_path} has no entries; nothing to check")
        return 0
    results = check_items(entries, items)
    for r in results:
        if r.found:
            print(f"found    {r.entry.label}  ->  {r.matched}")
        else:
            print(f"MISSING  {r.entry.label}")
    found = sum(r.found for r in results)
    print(f"{found} of {len(results)} known opportunities found")
    return 0 if found == len(results) else 1


def _ingest(paths: Paths, directory: Path) -> IngestSummary:
    """``atelier ingest`` on ``directory`` under the run lock (LockBusy when a run holds it)."""
    today, _ = _today_now()
    with run_lock(paths.lock, holder="ingest"):
        return ingest(
            directory,
            load_sources(paths.sources),
            pages_path=paths.browser_pages,
            queue_path=paths.needs_human,
            today=today,
        )


def _inbox_ingest(paths: Paths) -> Callable[[], dict[str, Any]]:
    """What the server runs after a saved page is uploaded: the ingest summary, or
    ``{"busy": ...}`` while a run holds the lock (the page is ingested by the next try)."""

    def run() -> dict[str, Any]:
        try:
            return asdict(_ingest(paths, paths.inbox))
        except LockBusy as exc:
            reason = str(exc).split(" (lock:", 1)[0]
            return {"busy": f"{reason}; run `atelier ingest` when it finishes"}

    return run


def _expand_runner(args: argparse.Namespace, hooks: Hooks, model: str) -> Runner | None:
    """The sandboxed ``claude`` runner for smart-filter expansion, with its own
    short hard timeout; None (built-in fallback only) with ``--no-ai`` or when ``claude`` is not found."""
    if args.no_ai:
        return None
    executable = args.claude or hooks.which("claude")
    if executable is None:
        return None
    return partial(default_runner, executable=executable, timeout=EXPAND_TIMEOUT, model=model)


def _me_runner_for(args: argparse.Namespace, hooks: Hooks) -> RunnerFor:
    """Per model alias, a guarded ``claude`` runner; None with ``--no-ai`` or when ``claude`` is not found."""
    executable = None if getattr(args, "no_ai", False) else args.claude or hooks.which("claude")
    if executable is None:
        return lambda model: None
    return lambda model: GuardedRunner(hooks.runner_factory(executable, model))


def cmd_me_suggest(args: argparse.Namespace, hooks: Hooks) -> int:
    service = build_service(_paths(args), _me_runner_for(args, hooks), models=args.models)
    try:
        out = service.suggest_now(args.model)
    except (MeError, SuggestError, ValueError, OSError) as exc:
        return _err(str(exc))
    print(f"what you are drawn to: {out['profile']}")
    for item in out["items"]:
        print(f"  [{item['status']}] {item['action']}: {item['term']} ({item['source']})")
    print(f"{len(out['items'])} suggestions saved; approve them on the You page")
    return 0


def cmd_me_rate(args: argparse.Namespace, hooks: Hooks) -> int:
    service = build_service(
        _paths(args), _me_runner_for(args, hooks), workers=args.workers, models=args.models
    )
    try:
        text = service.rate_now(
            mode=args.model,
            workers=args.workers,
            calibrate=args.calibrate,
            limit=args.limit,
            log=lambda line: print(line, flush=True),
        )
    except (Busy, MeError, ValueError, OSError) as exc:
        return _err(str(exc))
    print(text)
    return 0


def cmd_me_facts(args: argparse.Namespace, hooks: Hooks) -> int:
    """``atlr me facts FILE...``: load judged facts for the programs that exist now;
    ``--schema`` prints what a judge must return for a program, with your interests' names."""
    paths = _paths(args)
    try:
        if args.schema:
            found = load_fit(paths.fit).interests if paths.fit.exists() else ()
            schema = facts_schema({i.label: i.terms for i in found})
            print(json.dumps(schema, indent=2, ensure_ascii=False))
            return 0
        if not args.files:
            return _err("me facts: name a file of judged facts, or use --schema")
        service = build_service(paths, _me_runner_for(args, hooks), models=args.models)
        text = service.import_facts(
            [Path(f) for f in args.files], lambda line: print(line, flush=True)
        )
    except (Busy, MeError, ValueError, OSError) as exc:
        return _err(f"me facts: {exc}")
    print(text)
    return 0


def cmd_me_evidence(args: argparse.Namespace, hooks: Hooks) -> int:
    service = build_service(
        _paths(args), _me_runner_for(args, hooks), workers=args.workers, models=args.models
    )
    only = list(args.only or ())
    try:
        if args.stale:
            people = service.evidence_people()
            named = {p.id for p in select_people(people, only)}
            only = [i for i in stale_ids(people, service.store.load()) if i in named]
            if not only:
                print("nothing stale: every rating matches its person's current text")
                return 0
        text = service.evidence_now(
            model=args.model,
            workers=args.workers,
            limit=args.limit,
            only=only,
            log=lambda line: print(line, flush=True),
        )
    except (Busy, MeError, ValueError, OSError) as exc:
        return _err(str(exc))
    print(text)
    return 0


def cmd_me_thin(args: argparse.Namespace, hooks: Hooks) -> int:
    """Look up what people with no profile summary work on (OpenAlex, home pages), so they can
    be rated; the pipeline does the same on every refresh."""
    paths = _paths(args)
    if not paths.state.exists():
        return _err("no results yet; run `atelier run` first")
    env = _env(args, hooks)
    items = load_state(paths.state, today=env.today, warnings=[])
    warnings: list[str] = []
    cache, report = enrich_thin(
        items,
        load_thin(paths.thin),
        openalex=env.openalex,
        fetcher=Fetcher(env.client, env.delay, sleep=env.sleep),
        today=env.today,
        warnings=warnings,
        budget=args.budget,
        log=lambda line: print(line, flush=True),
    )
    try:
        with run_lock(paths.lock, holder="thin"):
            save_thin(paths.thin, cache)
    except LockBusy as exc:
        return _busy("thin", exc)
    for w in warnings:
        print(f"warning: {w}")
    print(
        f"looked at {report.looked_at}; {report.found} people now have text; "
        f"{len(report.empty)} have none and stay unrated"
        + (": " + ", ".join(sorted(report.empty)) if report.empty else "")
    )
    return 0


def cmd_serve(args: argparse.Namespace, hooks: Hooks) -> int:
    paths = _paths(args)
    store = TrackingStore(paths.tracking, backups=paths.tracking.parent / "backups")
    # One service, so one claude call runs at a time at one rate; search by meaning asks the
    # configured ``meaning`` model through its own runner on that service (only run_prompt
    # uses it).
    smart = SmartFilters(
        paths.tracking.parent / "smart_filters.json",
        _expand_runner(args, hooks, args.models.smart_filters),
        quick_runner=_expand_runner(args, hooks, args.models.meaning),
    )
    meaning = MeaningSearch(smart, paths.tracking.parent / "search_expansions.json")
    try:
        srv = make_server(
            paths.site,
            store,
            port=args.port,
            status_path=paths.tracking.parent / "status.json",
            inbox=Inbox(
                paths.inbox,
                ingest=_inbox_ingest(paths),
                refreshed=lambda: last_good_start(paths.tracking.parent / REFRESH_FILE),
            ),
            kits_dir=paths.tracking.parent / "applications",
            smart=smart,
            me=build_service(paths, _me_runner_for(args, hooks), models=args.models),
            meaning=meaning,
            weights_path=paths.tracking.parent / FILE_NAME,
            writing_dir=paths.writing,
            agents=agents_folder(hooks.home),
        )
    except OSError as exc:
        return _err(f"could not listen on 127.0.0.1:{args.port}: {exc}")
    print(
        f"serving {paths.site} at http://127.0.0.1:{srv.server_address[1]}/ (Ctrl-C stops)",
        flush=True,
    )
    hooks.serve(srv)
    return 0


def _cmd_gcal(args: argparse.Namespace, paths: Paths, store: TrackingStore) -> int:
    ledger_path = paths.tracking.parent / "gcal-sync.json"
    try:
        if args.gcal_record:
            done, gone = record_applied(ledger_path, Path(args.gcal_record))
            print(f"recorded {done} event(s) and {gone} removal(s) in {ledger_path}")
            return 0
        items, names, notice = program_list(paths.site / "data.json", store).read()
        ledger = read_ledger(ledger_path)
        kits = list_kits(paths.tracking.parent / "applications")
        plan = build_plan(items, store.known(), ledger, _today_now()[0], names, kits)
        if notice:
            print(f"atelier: {notice}", file=sys.stderr)
    except (OSError, ValueError) as exc:
        return _err(f"could not do the Google Calendar sync step: {exc}")
    print(json.dumps(plan, indent=2, sort_keys=True))
    return 0


def cmd_calendar(args: argparse.Namespace, hooks: Hooks) -> int:
    paths = _paths(args)
    store = TrackingStore(paths.tracking, backups=paths.tracking.parent / "backups")
    if args.gcal_plan or args.gcal_record:
        return _cmd_gcal(args, paths, store)
    try:
        folder = paths.tracking.parent / "applications"
        text = feed_text(program_list(paths.site / "data.json", store), store, folder)
    except (OSError, ValueError) as exc:
        return _err(f"could not build the calendar: {exc}")
    target = Path(args.write)
    try:
        atomic_write_bytes(target, text.encode("utf-8"))  # bytes: keep the CRLF line ends
    except OSError as exc:
        return _err(f"could not write {target}: {exc}")
    count = text.count("BEGIN:VEVENT")
    print(f"wrote {count} deadline event(s) to {target}")
    print(f"subscribe instead: webcal://127.0.0.1:{args.port}{CALENDAR_PATH}")
    return 0


def cmd_install(args: argparse.Namespace, hooks: Hooks) -> int:
    tools: dict[str, str] = {}
    for name in ("uv", "claude"):
        found = getattr(args, name) or hooks.which(name)
        if not found:
            return _err(f"could not find `{name}` on PATH; pass --{name} /absolute/path")
        tools[name] = found
    config = InstallConfig(
        repo=Path(args.root).resolve(),
        # absolute() but not resolve(): a symlink such as ~/.local/bin/claude points at a
        # versioned folder that disappears on update, so the stable link is kept.
        uv=Path(tools["uv"]).absolute(),
        claude=Path(tools["claude"]).absolute(),
        home=hooks.home,
        port=args.port,
        hour=args.hour,
        minute=args.minute,
    )
    return install(config, launchctl=None if args.no_load else hooks.launchctl, uid=hooks.uid)


def _busy(command: str, exc: LockBusy) -> int:
    reason = str(exc).split(" (lock:", 1)[0]
    return _err(f"skipped: {reason}; try `atelier {command}` again when it finishes")


def cmd_browser_login(args: argparse.Namespace, hooks: Hooks) -> int:
    """Under the run lock: a run's browser step uses the same Chrome profile."""
    try:
        with run_lock(_paths(args).lock, holder="browser-login"):
            return hooks.browser_login(args.site, Path(args.root) / PROFILE_DIR)
    except LockBusy as exc:
        return _busy("browser-login", exc)


def cmd_unblock(args: argparse.Namespace, hooks: Hooks) -> int:
    """``--list`` shows the queue (``--json`` for tools) without opening anything; otherwise
    one Chrome window handles the queue (under the run lock, as it rewrites the queue and the
    saved pages a run reads) and the summary is printed as JSON."""
    paths = _paths(args)
    if args.list:
        items = queue_listing(
            paths.needs_human, registry_urls(paths.sources, contacts=paths.contacts)
        )
        if args.json:
            print(json.dumps(items, indent=2))
        elif not items:
            print("Nothing needs a human click.")
        else:
            for item in items:
                print(f"{item['priority']}  {item['kind']:<9}  {item['url']}")
        return 0
    try:
        with run_lock(paths.lock, holder="unblock"):
            summary = hooks.unblock(Path(args.root), paths.sources)
    except LockBusy as exc:
        return _busy("unblock", exc)
    except (OSError, ValueError) as exc:
        return _err(str(exc))
    print(json.dumps(summary, sort_keys=True))
    return 0


def cmd_ingest(args: argparse.Namespace, hooks: Hooks) -> int:
    """Store the pages saved into DIR (default ``local/inbox``) for the browser sources; the
    summary is JSON with ``--json``. Under the run lock, as a run rewrites the same files."""
    del hooks
    paths = _paths(args)
    directory = Path(args.dir) if args.dir else paths.inbox
    if not directory.is_dir():
        return _err(f"{directory} is not a folder")
    try:
        summary = _ingest(paths, directory)
    except LockBusy as exc:
        return _busy("ingest", exc)
    except (OSError, ValueError) as exc:
        return _err(str(exc))
    if args.json:
        print(json.dumps(asdict(summary), indent=2))
        return 0
    for done in summary.ingested:
        print(f"ingested  {done['file']}  ->  {done['source']} ({done['saved_on']})")
    for skip in summary.skipped:
        print(f"skipped   {skip['file']}: {skip['reason']}")
    left = len(summary.remaining)
    print(
        f"{len(summary.ingested)} ingested, {len(summary.skipped)} skipped, "
        f"{left} page{'' if left == 1 else 's'} still queued for `atelier unblock`"
    )
    return 0


def cmd_uninstall(args: argparse.Namespace, hooks: Hooks) -> int:
    launchctl = None if args.no_load else hooks.launchctl
    return uninstall(hooks.home, launchctl=launchctl, uid=hooks.uid)


# ---- parser ----------------------------------------------------------------------------------


def _ranged(low: int, high: int) -> Callable[[str], int]:
    def parse(text: str) -> int:
        value = int(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"must be between {low} and {high}")
        return value

    return parse


def _non_negative(value: str) -> int:
    """A whole number of at least 0."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {value!r}") from None
    if number < 0:
        raise argparse.ArgumentTypeError(f"cannot be negative: {number}")
    return number


def _positive_minutes(value: str) -> float:
    """A finite number of minutes above 0."""
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {value!r}") from None
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError(f"must be a finite number above 0: {value!r}")
    return number


def _model_name(value: str) -> str:
    """A claude model alias (``opus``) or full id (``claude-opus-5-6``); anything else (a
    leading dash would read as a flag) is refused."""
    if not is_model_name(value):
        raise argparse.ArgumentTypeError(f"not a model alias or id: {value!r}")
    return value


def _rate_mode(value: str) -> str:
    """``auto`` (calibrate the configured pair), a model alias, or a full ``claude-`` id."""
    if value == "auto" or value in MODEL_ALIASES or value.startswith("claude-"):
        return _model_name(value)
    raise argparse.ArgumentTypeError(
        f"not auto, {', '.join(MODEL_ALIASES)} or a claude- model id: {value!r}"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="atelier", description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--root", default=str(ROOT), help="repository folder (default: %(default)s)"
    )
    parser.add_argument(
        "--sources",
        help="registry (default: DATA/sources.toml; DATA is $ATELIER_DATA, else ROOT/private-data, else ROOT/demo)",
    )
    parser.add_argument("--profile", help="interest profile (default: ROOT/local/profile.toml)")
    parser.add_argument("--state", help="state file (default: ROOT/data/state.json)")
    parser.add_argument("--site", help="site folder (default: ROOT/site)")
    sub = parser.add_subparsers(dest="command", required=True)

    health = sub.add_parser("health", help="show whether the daily refresh is healthy")
    health.add_argument("--notify", action="store_true", help="notify once if it is not")

    run = sub.add_parser("run", help="collect, rank and write the site")
    run.add_argument("--no-ai", action="store_true", help="skip every claude step")
    run.add_argument("--no-open", action="store_true", help="do not open the site afterwards")
    run.add_argument(
        "--if-due", action="store_true", help="full run only every 14 days, else light"
    )
    run.add_argument("--light", action="store_true", help="re-check program pages only")
    run.add_argument("--profile-budget", type=int, default=60, help="people profiled per run")
    run.add_argument("--claude", help="absolute path of the claude CLI")
    run.add_argument("--port", type=int, default=DEFAULT_PORT, help="local server port to open")
    run.add_argument("--dry-run", action="store_true", help="wire everything with fakes")
    reading = run.add_mutually_exclusive_group()
    reading.add_argument(
        "--browser",
        action="store_true",
        default=None,
        help='read fetch = "browser" sources in Chrome this run (see local/browser.toml)',
    )
    reading.add_argument(
        "--no-browser", dest="browser", action="store_false", help="skip the browser step"
    )
    run.set_defaults(
        func=cmd_run, model_steps={"model": "pipeline", "one_liner_model": "one_liners"}
    )
    health.set_defaults(func=cmd_health)

    login = sub.add_parser(
        "browser-login", help="log in once in the atelier Chrome profile (e.g. handshake)"
    )
    login.add_argument("site", help="the site to log in to: handshake")
    login.set_defaults(func=cmd_browser_login)

    unblock_cmd = sub.add_parser(
        "unblock", help="one Chrome window for pages that need a human click or sign-in"
    )
    unblock_cmd.add_argument("--list", action="store_true", help="show the queue, open nothing")
    unblock_cmd.add_argument("--json", action="store_true", help="with --list: print JSON")
    unblock_cmd.set_defaults(func=cmd_unblock)

    ingest_cmd = sub.add_parser(
        "ingest", help="use pages you saved from Chrome (Cmd-S) for the browser sources"
    )
    ingest_cmd.add_argument("dir", nargs="?", help="folder of saved pages (default: local/inbox)")
    ingest_cmd.add_argument("--json", action="store_true", help="print the summary as JSON")
    ingest_cmd.set_defaults(func=cmd_ingest)

    profile = sub.add_parser("profile", help="backfill professor profiles, then rewrite the site")
    profile.add_argument("--budget", type=int, default=60, help="people profiled this time")
    profile.add_argument("--claude", help="absolute path of the claude CLI")
    profile.set_defaults(
        func=cmd_profile, model_steps={"model": "pipeline", "one_liner_model": "one_liners"}
    )

    ol = sub.add_parser("one-liners", help="fill missing one-liners only, saving as it goes")
    ol.add_argument(
        "--model",
        type=_model_name,
        help="claude model alias or id for this step (default: local/models.toml one_liners)",
    )
    ol.add_argument("--claude", help="absolute path of the claude CLI")
    ol.add_argument(
        "--thin-min-works",
        type=int,
        default=2,
        help="min recent works to write a line without a summary (0: off)",
    )
    ol.add_argument("--chunk", type=int, default=60, help="people per save")
    ol.add_argument("--limit", type=int, help="stop after about this many new lines")
    ol.set_defaults(func=cmd_one_liners, model_steps={"model": "one_liners"})

    lab = sub.add_parser(
        "labcrawl",
        help="read each lab's own website for undergraduates and accuracy, then rewrite the site",
    )
    lab.add_argument("--budget", type=int, help="labs read this time (default: all that are due)")
    lab.add_argument("--workers", type=int, default=8, help="labs read in parallel")
    lab.add_argument("--max-age", type=int, default=30, help="days before a lab is read again")
    lab.add_argument("--force", action="store_true", help="read every lab again")
    lab.add_argument("--claude", help="absolute path of the claude CLI")
    lab.add_argument("--no-ai", action="store_true", help="read pages with code only")
    lab.add_argument(
        "--import",
        dest="import_files",
        nargs="+",
        metavar="FILE",
        help="import researched lab sites ([[person]] TOML) instead of reading labs",
    )
    lab.set_defaults(func=cmd_labcrawl, model=None, model_steps={"model": "labcrawl"})

    confirm = sub.add_parser(
        "confirm",
        help="re-read each program's page to confirm its deadline and who can apply",
    )
    confirm.add_argument("--no-ai", action="store_true", help="code only, no claude step")
    confirm.add_argument(
        "--model",
        type=_model_name,
        help="claude model for the cases code cannot settle (default: models.toml page_reader)",
    )
    confirm.add_argument("--claude", help="absolute path of the claude CLI")
    confirm.add_argument(
        "--budget", type=_non_negative, default=CONFIRM_BUDGET, help="pages read this time"
    )
    confirm.add_argument(
        "--max-age",
        type=_non_negative,
        default=CONFIRM_MAX_AGE,
        help="days before a page is read again",
    )
    confirm.add_argument(
        "--minutes",
        type=_positive_minutes,
        default=CONFIRM_MINUTES,
        help="stop the run after this long",
    )
    confirm.add_argument("--only", help="read only the item with this id")
    confirm.add_argument(
        "--no-web",
        dest="web",
        action="store_false",
        help="no web-enabled fallback for pages atlr cannot read",
    )
    confirm.add_argument(
        "--web-budget",
        type=_non_negative,
        default=CONFIRM_WEB_BUDGET,
        help="web-enabled fallback calls this time (default: %(default)s)",
    )
    confirm.add_argument(
        "--web-model",
        type=_model_name,
        help="claude model for the web-enabled fallback (default: models.toml web_fallback)",
    )
    confirm.add_argument(
        "--unreadable",
        action="store_true",
        help="print a deep-research prompt for the programs no page could be read for",
    )
    confirm.add_argument(
        "--import-research",
        metavar="FILE",
        help="import the TOML a deep-research run returned for --unreadable",
    )
    confirm.add_argument(
        "--verified",
        action="store_true",
        help=(
            "with --import-research: the answers were checked on the official pages, so any "
            "item may take one, kept beside its page reading; it only times the date the item "
            "shows or notes a different one, and never changes the date or the page's facts"
        ),
    )
    confirm.set_defaults(
        func=cmd_confirm,
        ai_timeout=CALL_TIMEOUT,
        web=True,
        model_steps={"model": "page_reader", "web_model": "web_fallback"},
    )

    contacts = sub.add_parser(
        "contacts", help="read profile pages for emails and lab links, then rewrite the site"
    )
    contacts.add_argument("--budget", type=int, help="people read this time")
    contacts.set_defaults(func=cmd_contacts)

    facts = sub.add_parser(
        "facts", help="look up dated recent work, citations and grants, then rewrite the site"
    )
    facts.add_argument(
        "--budget", type=_non_negative, help="people looked up (default: everybody who is due)"
    )
    facts.set_defaults(func=cmd_facts)

    out = sub.add_parser("export", help="write the facts for another project, without your ratings")
    out.add_argument("--format", choices=FORMS, default="csv", help="default: %(default)s")
    out.add_argument("--out", help=f"folder (default: ROOT/{EXPORT_FOLDER})")
    out.add_argument("--view", help="only what this view lists (local/views.toml or a built-in)")
    out.add_argument(
        "--interests", metavar="FILE", help="add interest_match from this fit.toml, by word rules"
    )
    out.add_argument("--with-contacts", action="store_true", help="also contacts.csv")
    out.add_argument("--with-mine", action="store_true", help="also mine.csv: stars, notes, fit")
    out.set_defaults(func=cmd_export)

    dismiss = sub.add_parser("dismiss", help="hide an item from now on (local/dismissed.json)")
    dismiss.add_argument("id", help="the item id shown in the site's details")
    dismiss.add_argument("--undo", action="store_true", help="bring a dismissed item back")
    dismiss.set_defaults(func=cmd_dismiss)

    reach = sub.add_parser("reach", help="getting there: where programs are and who pays")
    reach_sub = reach.add_subparsers(dest="reach_command", required=True)
    reach_import = reach_sub.add_parser(
        "import", help="geocode a reachability reading into private-data/reach.jsonl"
    )
    reach_import.add_argument("source", help="the readings (a JSON list)")
    reach_import.add_argument(
        "--gazetteer", help=f"offline gazetteer (default: local/{GAZETTEER}; see scripts/)"
    )
    reach_import.add_argument("--out", help="default: private-data/reach.jsonl")
    reach_import.set_defaults(func=cmd_reach_import)

    survey = sub.add_parser(
        "directory", help="every lab and person of the university, with sources"
    )
    survey_sub = survey.add_subparsers(dest="directory_command", required=True)
    survey_import = survey_sub.add_parser(
        "import", help="fold a survey of the departments into private-data/directory.json"
    )
    survey_import.add_argument("survey", help="the folder with the survey's JSON files")
    survey_import.add_argument(
        "--art", nargs="*", default=[], metavar="FILE", help="profiles of art professors (JSON)"
    )
    survey_import.set_defaults(func=cmd_directory_import)

    check = sub.add_parser("check", help="verify every known.toml entry was found")
    check.add_argument("--known", help="known list (default: DATA/known.toml)")
    check.set_defaults(func=cmd_check)

    serve = sub.add_parser("serve", help="serve the site on 127.0.0.1 with saved tracking")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    serve.add_argument(
        "--no-ai", action="store_true", help="smart filters use the built-in synonyms only"
    )
    serve.add_argument("--claude", help="path to the claude CLI for smart-filter expansion")
    serve.set_defaults(func=cmd_serve, model_steps={})

    me = sub.add_parser("me", help="your materials: suggested fit and per-item ratings")
    me_sub = me.add_subparsers(dest="me_command", required=True)
    me_suggest = me_sub.add_parser(
        "suggest", help="read your uploaded materials and suggest fit.toml edits"
    )
    me_suggest.add_argument("--model", type=_model_name, help="default: local/models.toml suggest")
    me_suggest.add_argument("--claude", help="absolute path of the claude CLI")
    me_suggest.set_defaults(func=cmd_me_suggest, model_steps={})
    me_rate = me_sub.add_parser(
        "rate", help="rate every person and opportunity 0-3 with parallel claude calls"
    )
    me_rate.add_argument(
        "--model",
        type=_rate_mode,
        help="a model alias or claude- id (default: models.toml rate); auto: calibrate "
        "rate_candidate against rate first, then use the candidate only if it holds up",
    )
    me_rate.add_argument("--workers", type=_ranged(1, 32), default=DEFAULT_WORKERS)
    me_rate.add_argument("--calibrate", type=_ranged(5, 200), default=DEFAULT_CALIBRATE)
    me_rate.add_argument("--limit", type=int, help="rate at most this many this run")
    me_rate.add_argument("--claude", help="absolute path of the claude CLI")
    me_rate.set_defaults(func=cmd_me_rate, model_steps={})

    me_facts = me_sub.add_parser(
        "facts", help="load a file of judged facts about the programs that exist now"
    )
    me_facts.add_argument("files", nargs="*", metavar="FILE", help="JSON, as --schema describes")
    me_facts.add_argument(
        "--schema", action="store_true", help="print the JSON Schema of one program's facts"
    )
    me_facts.set_defaults(func=cmd_me_facts, no_ai=True, model_steps={})

    me_thin = me_sub.add_parser(
        "thin", help="find what people with no profile summary work on (OpenAlex, home pages)"
    )
    me_thin.add_argument("--budget", type=_ranged(1, 2000), default=1000)
    me_thin.set_defaults(func=cmd_me_thin)
    me_ev = me_sub.add_parser(
        "evidence",
        help="rate people with a profile summary 1-5 with a concrete why and three signals",
    )
    me_ev.add_argument("--model", type=_model_name, help="default: local/models.toml evidence")
    me_ev.add_argument("--workers", type=_ranged(1, 32), default=DEFAULT_WORKERS)
    me_ev.add_argument("--limit", type=int, help="rate at most this many this run")
    me_ev.add_argument(
        "--only", action="append", metavar="NAME_OR_ID", help="rate only these (repeatable)"
    )
    me_ev.add_argument(
        "--stale",
        action="store_true",
        help="rate again only ratings that are out of date (text changed since, a thin why, "
        "a top fit with no thread), of those named by --only if given; unlike a refresh's "
        "re-rate, never-rated people are left for the plain command and there is no limit "
        "unless --limit",
    )
    me_ev.add_argument("--claude", help="absolute path of the claude CLI")
    me_ev.set_defaults(func=cmd_me_evidence, model_steps={})

    cal = sub.add_parser("calendar", help="write the deadline calendar (.ics) to a file")
    mode = cal.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", metavar="PATH", help="where to write the .ics file")
    mode.add_argument(
        "--gcal-plan", action="store_true", help="print the Google Calendar change set (JSON)"
    )
    mode.add_argument(
        "--gcal-record", metavar="APPLIED.json", help="record what was applied to Google Calendar"
    )
    cal.add_argument("--port", type=int, default=DEFAULT_PORT, help="port shown in the URL")
    cal.set_defaults(func=cmd_calendar)

    inst = sub.add_parser("install", help="launchd jobs (server, daily refresh) and a shortcut")
    inst.add_argument("--port", type=int, default=DEFAULT_PORT)
    inst.add_argument("--hour", type=_ranged(0, 23), default=9, help="daily refresh hour")
    inst.add_argument("--minute", type=_ranged(0, 59), default=0)
    inst.add_argument("--uv", help="absolute path of uv (default: from PATH)")
    inst.add_argument("--claude", help="absolute path of claude (default: from PATH)")
    inst.add_argument("--no-load", action="store_true", help="write files only, no launchctl")
    inst.set_defaults(func=cmd_install)

    uninst = sub.add_parser("uninstall", help="remove what install wrote")
    uninst.add_argument("--no-load", action="store_true", help="no launchctl, files only")
    uninst.set_defaults(func=cmd_uninstall)
    return parser


def main(argv: list[str] | None = None, *, hooks: Hooks | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    args = build_parser().parse_args(argv)
    if hasattr(args, "model_steps"):  # an AI command: local/models.toml picks its models
        try:
            args.models = load_models(Path(args.root) / MODELS_FILE)
        except ValueError as exc:
            if args.command not in KEEP_RUNNING:
                return _err(str(exc))
            # The daily refresh and the server must not stop on a typo: say so, and go on
            # with the built-in models (validated, the top model everywhere).
            warning = f"{exc}; using the built-in models"
            print(f"atelier: warning: {warning}", file=sys.stderr)
            args.models = Models()
            args.config_warnings = [warning]
        for attr, step in args.model_steps.items():
            if getattr(args, attr, None) is None:  # a --model flag wins
                setattr(args, attr, getattr(args.models, step))
        if args.command == "one-liners":
            args.one_liner_model = args.model
    func: Callable[[argparse.Namespace, Hooks], int] = args.func
    return func(args, hooks or Hooks())
