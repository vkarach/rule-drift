"""Contracts shared by every module. Announce changes to the whole team."""
from dataclasses import dataclass, field
from typing import Literal

Risk = Literal["LOW", "MEDIUM", "HIGH"]
RISK_ORDER: dict[str, int] = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}


@dataclass(frozen=True)
class Location:
    file: str  # relative to the project, forward slashes
    start_line: int
    end_line: int


@dataclass(frozen=True)
class Fragment:
    language: str  # "python" | "javascript"
    loc: Location
    span: tuple[int, int]  # byte range used for patching
    symbol: str  # enclosing function or key, may be ""
    form: Literal["accept", "reject"]
    tree: tuple  # language-neutral condition tree with name placeholders
    bindings: tuple[tuple[str, str], ...]  # placeholder -> local name
    text: str  # source text, for the report
    decision: str = ""  # observable use, when known


@dataclass(frozen=True)
class Finding:
    id: str  # hash of the sorted set of normalized forms in the group
    rule: str  # RD001 | RD002 | RD003
    risk: Risk
    locations: tuple[Fragment, ...]
    difference: tuple[str, ...] = ()
    edits_required: int = 0
    hint: str = ""
    ignored: bool = False
    introduced_by_patch: bool = False


@dataclass(frozen=True)
class PathResult:
    name: str
    after_one_edit: str  # PASS | FAIL | error
    after_all_edits: str
    note: str = ""  # why a result is an error


@dataclass(frozen=True)
class Experiment:
    target: str = ""  # file:symbol
    attribute: str = ""
    edits_required: int = 0
    paths: tuple[PathResult, ...] = ()
    tests_after: str = ""  # existing tests after all edits: PASS | FAIL | error
    diff_one: str = ""
    diff_all: str = ""
    error: str = ""  # why the experiment did not complete


@dataclass
class Report:
    tool_version: str
    config_hash: str
    input_hash: str
    risk: Risk
    findings: list[Finding] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)  # any entry makes the check incomplete
    base: str = ""  # commit the patch is compared with, empty without --base
    experiment: Experiment | None = None  # set only with --experiment
    analysis_notes: list[str] = field(default_factory=list)
    coverage: dict[str, int] = field(default_factory=dict)
    critical: list[str] = field(default_factory=list)  # conditions not analysed; any entry makes the check incomplete

    @property
    def incomplete(self) -> bool:
        return bool(self.unreadable or self.critical)
