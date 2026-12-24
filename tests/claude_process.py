"""Stands in for the ``subprocess`` that ``collectors.discovery`` starts ``claude`` with: it keeps what the
real command line, environment and input are, and answers. No process is started."""

import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


def envelope(result: str = "[]", **extra: Any) -> str:
    return json.dumps(
        {"type": "result", "subtype": "success", "is_error": False, "result": result, **extra}
    )


@dataclass
class Started:
    args: list[str]
    options: dict[str, Any]  # what Popen was given: cwd, env, ...
    listing: list[str]  # what was in its folder
    input: str = ""
    timeout: float | None = None

    def value(self, flag: str) -> str:
        return self.args[self.args.index(flag) + 1] if flag in self.args else ""


@dataclass
class FakeProcesses:
    """``monkeypatch.setattr(discovery, "subprocess", FakeProcesses(answer))``."""

    answer: Callable[[str], str] = lambda _prompt: envelope()  # stdout for an input
    returncode: int = 0
    starting: OSError | None = None  # raised instead of starting
    started: list[Started] = field(default_factory=list)

    PIPE = subprocess.PIPE
    DEVNULL = subprocess.DEVNULL
    TimeoutExpired = subprocess.TimeoutExpired

    def Popen(self, args: list[str], **options: Any) -> "_Process":
        if self.starting is not None:
            raise self.starting
        self.started.append(Started(args, options, os.listdir(options["cwd"])))
        return _Process(self, self.started[-1])

    @property
    def last(self) -> Started:
        return self.started[-1]


@dataclass
class _Process:
    owner: FakeProcesses
    call: Started

    @property
    def returncode(self) -> int:
        return self.owner.returncode

    def communicate(self, input: str, timeout: float) -> tuple[str, None]:
        self.call.input, self.call.timeout = input, timeout
        return self.owner.answer(input), None
