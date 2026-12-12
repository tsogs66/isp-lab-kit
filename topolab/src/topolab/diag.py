"""Diagnostics: every finding of every check, with a stable code so CI can allow/deny specific ones."""
from __future__ import annotations

from dataclasses import dataclass, asdict

LEVELS = ("error", "warning", "info")


@dataclass(frozen=True)
class Diagnostic:
    level: str
    code: str
    message: str
    where: str = ""

    def as_dict(self):
        return asdict(self)

    def __str__(self):
        w = f" [{self.where}]" if self.where else ""
        return f"{self.level.upper():7} {self.code}{w}: {self.message}"
