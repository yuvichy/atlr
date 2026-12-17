"""Student profile loaded from a local TOML file."""

import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Profile:
    class_year: int
    citizenship: str
    pay: str
    include_fields: tuple[str, ...]
    exclude_fields: tuple[str, ...]
    openalex_topics: tuple[str, ...] = ()


# OpenAlex search phrases must be specific: short acronyms ("ai", "cs", "ml") match noise.
MIN_TOPIC_LENGTH = 4


def _openalex_topics(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(
        isinstance(t, str) and len(t.strip()) >= MIN_TOPIC_LENGTH for t in value
    ):
        raise ValueError(
            "openalex_topics must be a list of specific phrases "
            f"(at least {MIN_TOPIC_LENGTH} characters; not acronyms such as 'ai', 'cs', 'ml')"
        )
    return tuple(t.strip() for t in value)


def load_profile(path: Path) -> Profile:
    if not path.is_file():
        raise FileNotFoundError(f"profile file not found: {path}")
    data = tomllib.loads(path.read_text())
    return Profile(
        class_year=int(data["class_year"]),
        citizenship=str(data["citizenship"]),
        pay=str(data["pay"]),
        include_fields=tuple(data.get("include_fields", [])),
        exclude_fields=tuple(data.get("exclude_fields", [])),
        openalex_topics=_openalex_topics(data.get("openalex_topics", [])),
    )
