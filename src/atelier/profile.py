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
    )
