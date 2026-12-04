"""Preflight report: problems and warnings found before the world build starts."""

from dataclasses import dataclass, field
from typing import List


@dataclass(frozen=True)
class Finding:
    key: str
    message: str


def counted(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


@dataclass
class PreflightReport:
    problems: List[Finding] = field(default_factory=list)
    warnings: List[Finding] = field(default_factory=list)

    def problem(self, key: str, message: str) -> None:
        """Record a problem; an exact duplicate (one block checked by two stages) is dropped."""
        finding = Finding(key, message)
        if finding not in self.problems:
            self.problems.append(finding)

    def warning(self, key: str, message: str) -> None:
        self.warnings.append(Finding(key, message))

    @property
    def has_problems(self) -> bool:
        return bool(self.problems)

    @classmethod
    def merge(cls, *reports: "PreflightReport") -> "PreflightReport":
        """New report with findings in report order, exact duplicates dropped."""
        merged = cls()
        for report in reports:
            for finding in report.problems:
                if finding not in merged.problems:
                    merged.problems.append(finding)
            for finding in report.warnings:
                if finding not in merged.warnings:
                    merged.warnings.append(finding)
        return merged

    def body(self) -> str:
        sections = []
        for title, findings in (("Problems", self.problems), ("Warnings", self.warnings)):
            if findings:
                lines = [f"  {finding.key}: {finding.message}" for finding in findings]
                sections.append("\n".join([f"{title}:", *lines]))
        return "\n\n".join(sections)

    def format(self) -> str:
        if not self.problems and not self.warnings:
            return "Preflight passed."
        header = (
            f"Preflight found {counted(len(self.problems), 'problem')}, "
            f"{counted(len(self.warnings), 'warning')}."
        )
        return f"{header}\n\n{self.body()}"
