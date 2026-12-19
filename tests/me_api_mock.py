"""A mocked ``/api/me*`` for the You page's materials, suggestions and ratings, served through
Playwright route interception (no socket is opened; the live port is never touched).

The page is loaded from ``http://127.0.0.1:8099/`` so it runs in server mode; every request to
any other host is aborted. The contract is the /api/me routes in atelier.server.
"""

import json
import mimetypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

ORIGIN = "http://127.0.0.1:8099"
TOKEN = "tok-me-1"

RESUME = {
    "name": "resume.pdf",
    "kind": "resume",
    "bytes": 84213,
    "uploaded": "2026-12-18T10:00:00-06:00",
    "text_chars": 2310,
}
ESSAY = {
    "name": "essay-on-genes.md",
    "kind": "writing",
    "bytes": 5120,
    "uploaded": "2026-12-18T10:05:00-06:00",
    "text_chars": 4900,
}


def suggestion(sid: str, action: str, term: str, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": sid,
        "action": action,
        "term": term,
        "reason": f"Your materials point to {term}.",
        "quote": f"a line about {term} from the file",
        "source": "resume.pdf",
        "status": "pending",
    }
    base.update(kw)
    return base


def suggestions_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "created": "2026-12-19T09:00:00-06:00",
        "model": "sonnet",
        "profile": "You are drawn to designing things that work in the wild: proteins, models, tools.",
        "items": [
            suggestion("s1", "add_interest", "protein design", group="Computational biology"),
            suggestion("s2", "remove_interest", "astrophysics", source="essay-on-genes.md"),
            suggestion("s3", "add_exclusion", "accounting"),
        ],
    }


@dataclass
class MeApi:
    materials: list[dict[str, Any]] = field(default_factory=list)
    suggestions: dict[str, Any] | None = None
    ratings: dict[str, Any] = field(
        default_factory=lambda: {
            "rated": 0,
            "total": 40,
            "model": "",
            "running": False,
            "calibration": None,
        }
    )
    suggest_running: bool = False
    suggest_error: str | None = None
    apply_errors: list[dict[str, str]] = field(default_factory=list)
    tiers: dict[str, int] = field(
        default_factory=lambda: {"core": 41, "maybe": 90, "off-topic": 12}
    )
    log: list[dict[str, Any]] = field(default_factory=list)
    refuse: str = ""  # a non-empty value makes uploads answer 400 with this error

    def doc(self) -> dict[str, Any]:
        return {
            "token": TOKEN,
            "materials": self.materials,
            "suggestions": self.suggestions,
            "jobs": {
                "suggest": {"running": self.suggest_running, "error": self.suggest_error},
                "rate": {"running": self.ratings["running"], "error": None, "message": None},
            },
            "ratings_summary": self.ratings,
        }

    def finish_suggest(self) -> None:
        self.suggest_running = False
        self.suggestions = suggestions_doc()

    def requests(self, method: str, path: str) -> list[dict[str, Any]]:
        return [r for r in self.log if r["method"] == method and r["path"] == path]

    def handle(
        self, method: str, path: str, headers: dict[str, str], body: bytes
    ) -> tuple[int, Any]:
        self.log.append({"method": method, "path": path, "headers": headers, "body": body})
        if method != "GET" and headers.get("x-atelier-token") != TOKEN:
            return 403, {"error": "missing or stale token; reload"}
        if (method, path) == ("GET", "/api/me"):
            return 200, self.doc()
        if (method, path) == ("POST", "/api/me/materials"):
            if self.refuse:
                return 400, {"error": self.refuse}
            self.materials.append(
                {
                    "name": unquote(headers["x-atelier-filename"]),
                    "kind": headers["x-atelier-kind"],
                    "bytes": len(body),
                    "uploaded": "2026-12-19T10:00:00-06:00",
                    "text_chars": len(body),
                }
            )
            return 200, {"materials": self.materials}
        if method == "DELETE" and path.startswith("/api/me/materials/"):
            gone = unquote(path.rsplit("/", 1)[1])
            self.materials = [m for m in self.materials if m["name"] != gone]
            return 200, {"materials": self.materials}
        if (method, path) == ("POST", "/api/me/suggest"):
            self.suggest_running = True
            return 202, {"running": True, "started": True}
        if (method, path) == ("POST", "/api/me/suggestions/apply"):
            req = json.loads(body)
            if not req["ids"] and req["action"] == "apply":
                assert self.suggestions is not None
                self.suggestions["profile_approved"] = True
            status = "applied" if req["action"] == "apply" else "dismissed"
            assert self.suggestions is not None
            for item in self.suggestions["items"]:
                if item["id"] in req["ids"] and item["status"] == "pending":
                    item["status"] = status
            return 200, {**self.suggestions, "errors": self.apply_errors, "tiers": self.tiers}
        if (method, path) == ("POST", "/api/me/rate"):
            self.ratings["running"] = True
            return 202, {"running": True, "started": True}
        return 404, {"error": "not found"}


def serve(site: Path, api: MeApi, route: Any) -> None:
    """Playwright route handler: the site's files, the mocked API, nothing else."""
    req = route.request
    url = urlparse(req.url)
    if f"{url.scheme}://{url.netloc}" != ORIGIN:
        return route.abort()
    path = url.path
    if path == "/api/state":
        api.log.append(
            {
                "method": req.method,
                "path": path,
                "headers": req.headers,
                "body": req.post_data_buffer or b"",
            }
        )
        if req.method == "GET":
            return route.fulfill(status=204, headers={"ETag": '"empty"'}, body="")
        return route.fulfill(status=200, headers={"ETag": '"1"'}, body="{}")
    if path.startswith("/api/me"):
        status, out = api.handle(req.method, path, req.headers, req.post_data_buffer or b"")
        return route.fulfill(status=status, content_type="application/json", body=json.dumps(out))
    if path.startswith("/api/"):
        return route.fulfill(status=404, content_type="application/json", body="{}")
    target = site / ("index.html" if path == "/" else path.lstrip("/"))
    if not target.is_file() or site.resolve() not in target.resolve().parents:
        return route.fulfill(status=404, body="")
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return route.fulfill(status=200, content_type=ctype, body=target.read_bytes())
