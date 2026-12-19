"""Shared fixtures: no test may reach real DNS through the address guard."""

import os
import socket
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

PUBLIC_IP = "93.184.216.34"


def public_lookup(host: str, port: object, *args: Any, **kwargs: Any) -> list[Any]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 443))]


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from atelier import netguard

    monkeypatch.setattr(netguard, "_getaddrinfo", public_lookup)
    yield


@pytest.fixture(autouse=True)
def _no_real_notifications(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """A failed run notifies; no test may reach the real macOS notification centre."""
    from atelier import refresh_health

    sent: list[list[str]] = []
    monkeypatch.setattr(refresh_health, "_spawn", lambda cmd, **kw: sent.append(cmd))
    return sent


REGISTRY_FIXTURE = Path(__file__).parent / "fixtures" / "registry" / "sources.toml"
FIXTURE_OVERRIDES = tuple(
    (entry["name"], entry["url"])
    for entry in tomllib.loads(REGISTRY_FIXTURE.read_text())["source"]
    if entry.get("robots_override")
)


def pytest_configure(config: pytest.Config) -> None:
    """The invented registry fixture's robots_override sources get the code-side approval for
    the whole session (test modules load the fixture at import); the shipped code approves only
    the user's own sources, by digest."""
    from atelier.collectors import public

    extra = {public.override_digest(name, url) for name, url in FIXTURE_OVERRIDES}
    public.APPROVED_OVERRIDE_DIGESTS = public.APPROVED_OVERRIDE_DIGESTS | extra


# ---- CI sharding --------------------------------------------------------------------------------
#
# CI splits the suite across parallel jobs with ATELIER_SHARD=<i>/<n> (1-based). Whole files go to
# one shard, so module-scoped fixtures (a browser, a built site) are built once; files are dealt
# greedily by weight (a browser test costs about as much as BROWSER_WEIGHT plain ones), the
# heaviest first, so the shards finish close together. Every job collects the same items in the
# same order, so the deal is identical in each and every file lands in exactly one shard. CI
# combines the shards' coverage and enforces 100% on the total; unset, nothing is deselected.
BROWSER_WEIGHT = 15


def shard_files(items: list[pytest.Item], shards: int) -> list[set[str]]:
    weights: dict[str, int] = {}
    for item in items:
        cost = BROWSER_WEIGHT if item.get_closest_marker("browser") else 1
        weights[str(item.path)] = weights.get(str(item.path), 0) + cost
    bins: list[set[str]] = [set() for _ in range(shards)]
    load = [0] * shards
    for path in sorted(weights, key=lambda p: (-weights[p], p)):
        k = load.index(min(load))
        bins[k].add(path)
        load[k] += weights[path]
    return bins


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    spec = os.environ.get("ATELIER_SHARD")
    if not spec:
        return
    index, total = (int(x) for x in spec.split("/"))
    if not 1 <= index <= total:
        raise pytest.UsageError(f"ATELIER_SHARD={spec}: want <i>/<n> with 1 <= i <= n")
    mine = shard_files(items, total)[index - 1]
    keep = [i for i in items if str(i.path) in mine]
    config.hook.pytest_deselected(items=[i for i in items if str(i.path) not in mine])
    items[:] = keep


@pytest.fixture(autouse=True)
def _no_data_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """The user's own ATELIER_DATA must never point a test at real data."""
    monkeypatch.delenv("ATELIER_DATA", raising=False)
