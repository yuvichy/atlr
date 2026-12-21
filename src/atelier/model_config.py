"""``local/models.toml``: which claude model each AI step uses (start from
``models.example.toml``; a missing file means the built-in defaults below).

Decided 2026-12-21: quality comes before cost. So every
judgment step defaults to the top model, ``claude-opus-5-6``. The one exception is
``rate_candidate``: ``atelier me rate --model auto`` compares two *different* models on a
sample, so the candidate defaults to ``claude-sonnet-5-6`` (see docs/rating.md).

The file holds ``default`` (every step not named) and any step of ``STEPS``; each value is a
claude model alias (``opus``, ``sonnet``, ``haiku``) or a full id (``claude-opus-5-6``).
A ``--model`` flag on the command line still wins for that run.
"""

import re
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

MODELS_FILE = Path("local") / "models.toml"
TOP_MODEL = "claude-opus-5-6"
SECOND_MODEL = "claude-sonnet-5-6"
MODEL_ALIASES = ("opus", "sonnet", "haiku")

# The same shape ``collectors.discovery.runner_command`` accepts (no leading dash, so a name
# can never read as a flag), so a name accepted here never fails later at the runner.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\[\]-]*")


def is_model_name(value: object) -> bool:
    """A claude model alias or full id the runner will pass to ``--model``."""
    return isinstance(value, str) and _NAME.fullmatch(value) is not None


@dataclass(frozen=True)
class Models:
    """The model for each AI step."""

    pipeline: str = TOP_MODEL  # atelier run / profile: discovery, profiles, one-liners
    one_liners: str = TOP_MODEL  # atelier one-liners
    labcrawl: str = TOP_MODEL  # lab-site sentences code cannot classify
    page_reader: str = TOP_MODEL  # atelier confirm: deadlines and eligibility from a page
    web_fallback: str = TOP_MODEL  # atelier confirm: domain-scoped WebFetch fallback
    smart_filters: str = TOP_MODEL  # smart-filter expansion (atelier serve)
    meaning: str = TOP_MODEL  # search by meaning (atelier serve); measured ~5 s a call
    suggest: str = TOP_MODEL  # fit.toml suggestions, from materials or corrections
    rate: str = TOP_MODEL  # the 0-3 rating; the reference model of --model auto
    rate_candidate: str = SECOND_MODEL  # the model --model auto tests against ``rate``
    evidence: str = TOP_MODEL  # the 1-5 evidence rating


STEPS = tuple(f.name for f in fields(Models))


def load_models(path: Path) -> Models:
    """Read and validate ``path`` (``local/models.toml``); missing means the defaults.
    Raises ValueError naming the file and the bad setting."""
    if not path.exists():
        return Models()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: invalid TOML: {exc}") from exc
    unknown = sorted(set(data) - {"default", *STEPS})
    if unknown:
        raise ValueError(f"models.toml: unknown settings: {', '.join(unknown)}")
    for key, value in data.items():
        if not is_model_name(value):
            raise ValueError(f"models.toml: {key} must be a model alias or id, e.g. {TOP_MODEL}")
    default = data.get("default")
    chosen = {s: data.get(s, default) for s in STEPS}
    return Models(**{s: v for s, v in chosen.items() if v is not None})
