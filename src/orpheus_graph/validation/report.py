"""The validation report: a list of findings, each with a severity, code, location, message."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class Finding:
    severity: Severity
    code: str
    location: str
    message: str

    def __str__(self) -> str:
        return f"{self.severity.value}[{self.code}] {self.location}: {self.message}"


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)

    def add(self, severity: Severity, code: str, location: str, message: str) -> None:
        self.findings.append(Finding(severity, code, location, message))

    def error(self, code: str, location: str, message: str) -> None:
        self.add(Severity.ERROR, code, location, message)

    def warning(self, code: str, location: str, message: str) -> None:
        self.add(Severity.WARNING, code, location, message)

    def info(self, code: str, location: str, message: str) -> None:
        self.add(Severity.INFO, code, location, message)

    def _of(self, severity: Severity) -> list[Finding]:
        return [f for f in self.findings if f.severity is severity]

    @property
    def errors(self) -> list[Finding]:
        return self._of(Severity.ERROR)

    @property
    def warnings(self) -> list[Finding]:
        return self._of(Severity.WARNING)

    @property
    def infos(self) -> list[Finding]:
        return self._of(Severity.INFO)

    @property
    def ok(self) -> bool:
        return not self.errors

    def codes(self) -> set[str]:
        return {f.code for f in self.findings}

    def __iter__(self) -> Iterator[Finding]:
        return iter(self.findings)

    def __len__(self) -> int:
        return len(self.findings)

    def summary(self) -> str:
        head = (f"{len(self.errors)} error(s), {len(self.warnings)} warning(s), "
                f"{len(self.infos)} note(s)")
        lines = [str(f) for f in self.errors]
        return head + ("\n" + "\n".join(lines) if lines else "")

    def to_dict(self) -> list[dict[str, str]]:
        return [{"severity": f.severity.value, "code": f.code, "location": f.location,
                 "message": f.message} for f in self.findings]
