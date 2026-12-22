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
from dataclasses import dataclass, fields, replace
from pathlib import Path

MODELS_FILE = Path("local") / "models.toml"
TOP_MODEL = "claude-opus-5-6"
SECOND_MODEL = "claude-sonnet-5-6"
MODEL_ALIASES = ("opus", "sonnet", "haiku")
# What each alias resolved to, observed 2026-12-21 from the ``modelUsage`` of one
# ``claude -p --model <alias>`` call each. Used only to compare saved work ("opus" and
# "claude-opus-5-6" wrote the same rating), never to choose a model.
_RESOLVED = {"opus": TOP_MODEL, "sonnet": SECOND_MODEL, "haiku": "claude-haiku-5-5"}

# The same shape ``collectors.discovery.runner_command`` accepts (no leading dash, so a name
# can never read as a flag), so a name accepted here never fails later at the runner.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\[\]-]*")


def is_model_name(value: object) -> bool:
    """A claude model alias or full id the runner will pass to ``--model``."""
    return isinstance(value, str) and _NAME.fullmatch(value) is not None


def canonical_model(name: str) -> str:
    """The full id an alias stands for (``opus`` -> ``claude-opus-5-6``); other names as given."""
    return _RESOLVED.get(name, name)


@dataclass(frozen=True)
class Models:
    """The model for each AI step."""

    pipeline: str = TOP_MODEL  # atelier run / profile: discovery, profiles
    one_liners: str = TOP_MODEL  # one-liners, in run, profile and atelier one-liners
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
    Raises ValueError naming the file and the bad setting (``auto`` is a mode of
    ``atelier me rate``, never a step's model). ``rate_candidate`` never inherits ``default``;
    unnamed, it is the top model or the second, whichever ``rate`` is not."""
    if not path.exists():
        return Models()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{path}: could not be read ({type(exc).__name__})") from exc
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: invalid TOML: {exc}") from exc
    unknown = sorted(set(data) - {"default", *STEPS})
    if unknown:
        raise ValueError(f"models.toml: unknown settings: {', '.join(unknown)}")
    for key, value in data.items():
        if not is_model_name(value) or value == "auto":
            raise ValueError(f"models.toml: {key} must be a model alias or id, e.g. {TOP_MODEL}")
    default = data.get("default")
    # ``rate_candidate`` never takes ``default``: it is the *second* model of the
    # ``me rate --model auto`` pair, so unnamed it is whichever of the top two is not ``rate``.
    chosen = {s: data.get(s, default) for s in STEPS if s != "rate_candidate"}
    models = Models(**{s: v for s, v in chosen.items() if v is not None})
    candidate = data.get("rate_candidate") or (
        TOP_MODEL if canonical_model(models.rate) == SECOND_MODEL else SECOND_MODEL
    )
    return replace(models, rate_candidate=candidate)


def check_rate_pair(rate: str, candidate: str) -> None:
    """Raise ValueError when ``me rate --model auto`` would compare a model with itself.
    Checked only there, so a one-model file never costs run or serve their settings."""
    if canonical_model(rate) == canonical_model(candidate):
        raise ValueError(
            f"models.toml: rate_candidate must differ from rate (both {rate}) for "
            "--model auto; name a second model, e.g. rate_candidate = "
            f'"{SECOND_MODEL if canonical_model(rate) != SECOND_MODEL else TOP_MODEL}"'
        )
