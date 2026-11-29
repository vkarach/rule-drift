"""Surgical condition patcher and unified diff generator (Stage 4 X1).

Strictly aligned with `model.Fragment` (`loc`, `span: tuple[int, int]`, `form`,
`tree: tuple`, `bindings: tuple[tuple[str, str], ...]`, `language`):
- Resolves the unique local object name from each Fragment's `bindings` & `tree`.
- Raises `PatchError` if zero or more than one candidate objects exist (Plan L323).
- Patches exact UTF-8 byte spans right-to-left:
    - accept form: `(<cond>) && obj.attr` (JS/TS) / `(<cond>) and obj.attr` (Python)
    - reject form: `(<cond>) || !obj.attr` (JS/TS) / `(<cond>) or not obj.attr` (Python)
- Produces deterministic POSIX-header unified diffs with LF line endings.
"""

from __future__ import annotations

import difflib
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..model import Fragment
from ..normalize import is_node


class PatchError(ValueError):
    """Raised when a fragment cannot be unambiguously patched."""


def check_span(span: tuple[int, int], size: int, file: str) -> tuple[int, int]:
    """The byte span must lie inside the file and not be empty."""
    start, end = span
    if start < 0 or end > size or start >= end:
        raise PatchError(f"Invalid byte span {span} for {file} (size {size})")
    return start, end


@dataclass(frozen=True)
class PatchResult:
    """Patched file contents and deterministic unified diff."""

    patched_files: dict[str, str]
    unified_diff: str
    patched_locations: tuple[str, ...]


def is_javascript(fragment: Fragment) -> bool:
    return fragment.language in ("javascript", "typescript")


def _collect_attr_base_placeholders(node: Any, out: set[str]) -> None:
    """Collect variable/placeholder names that own attributes in a Fragment tuple tree."""
    if not is_node(node):
        return
    tag = node[0]
    if tag in ("attr", "optional_attr") and len(node) == 3:
        obj = node[1]
        if isinstance(obj, str):
            out.add(obj)
        elif isinstance(obj, tuple) and len(obj) == 2 and obj[0] in ("var", "name", "id"):
            out.add(str(obj[1]))
        else:
            _collect_attr_base_placeholders(obj, out)
        return
    for child in node[1:]:
        if isinstance(child, tuple):
            _collect_attr_base_placeholders(child, out)


def resolve_candidate_object(fragment: Fragment) -> str:
    """Resolve the unique local object identifier to attach `.<attribute>` to.

    Raises `PatchError` if zero or more than one candidate objects exist.
    """
    binding_map = dict(fragment.bindings)
    attr_placeholders: set[str] = set()
    _collect_attr_base_placeholders(fragment.tree, attr_placeholders)

    candidates: set[str] = set()
    for ph in attr_placeholders:
        if ph in binding_map:
            candidates.add(binding_map[ph])
        elif not ph.startswith("$"):
            candidates.add(ph)

    if not candidates and binding_map:
        candidates = set(binding_map.values())

    loc_s = f"{fragment.loc.file}:{fragment.loc.start_line}"
    if len(candidates) == 0:
        raise PatchError(f"Cannot patch {loc_s}: no candidate object found in bindings.")
    if len(candidates) > 1:
        names = ", ".join(sorted(candidates))
        raise PatchError(f"Cannot patch {loc_s}: ambiguous candidate objects ({names}).")
    return next(iter(candidates))


def build_patched_condition(fragment: Fragment, original_cond: str, attribute: str) -> str:
    """Build patched condition respecting language and accept/reject form."""
    obj = resolve_candidate_object(fragment)
    cond = original_cond.strip()

    if fragment.language == "python":
        if fragment.form == "accept":
            return f"({cond}) and {obj}.{attribute}"
        return f"({cond}) or not {obj}.{attribute}"

    if is_javascript(fragment):
        if fragment.form == "accept":
            return f"({cond}) && {obj}.{attribute}"
        return f"({cond}) || !{obj}.{attribute}"

    raise PatchError(f"Unsupported language for patching: {fragment.language!r}")


def _make_unified_diff(file_path: str, old_text: str, new_text: str) -> str:
    old_lines = old_text.replace("\r\n", "\n").splitlines(keepends=True)
    new_lines = new_text.replace("\r\n", "\n").splitlines(keepends=True)
    return "".join(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"a/{file_path}",
            tofile=f"b/{file_path}",
            lineterm="\n",
        )
    )


def patch_files(
    file_contents: Mapping[str, str],
    fragments: Sequence[Fragment],
    attribute: str,
) -> PatchResult:
    """Patch every fragment's span in `file_contents` and return updated files + unified diff."""
    if not attribute or not attribute.replace("_", "").isalnum():
        raise PatchError(f"Invalid attribute name: {attribute!r}")
    if not fragments:
        raise PatchError("No fragments provided to patch.")

    by_file: dict[str, list[Fragment]] = defaultdict(list)
    for frag in fragments:
        by_file[frag.loc.file].append(frag)

    patched_files: dict[str, str] = {}
    diffs: list[str] = []
    locations: list[str] = []

    for file_path in sorted(by_file):
        if file_path not in file_contents:
            raise PatchError(f"Missing source content for file: {file_path}")

        raw_text = file_contents[file_path]
        raw_bytes = raw_text.encode("utf-8")

        seen_spans: set[tuple[int, int]] = set()
        file_frags: list[Fragment] = []
        for frag in sorted(by_file[file_path], key=lambda f: f.span[0], reverse=True):
            if frag.span in seen_spans:
                continue
            seen_spans.add(frag.span)
            file_frags.append(frag)

        for prev, curr in zip(file_frags, file_frags[1:]):
            if curr.span[1] > prev.span[0]:
                raise PatchError(
                    f"Overlapping spans in {file_path}: {curr.span} and {prev.span}"
                )

        mut_bytes = bytearray(raw_bytes)
        for frag in file_frags:
            start, end = check_span(frag.span, len(mut_bytes), file_path)
            orig_cond = bytes(mut_bytes[start:end]).decode("utf-8")
            replacement = build_patched_condition(frag, orig_cond, attribute)
            mut_bytes[start:end] = replacement.encode("utf-8")
            locations.append(f"{frag.loc.file}:{frag.loc.start_line}")

        new_text = bytes(mut_bytes).decode("utf-8")
        patched_files[file_path] = new_text
        diff_text = _make_unified_diff(file_path, raw_text, new_text)
        if diff_text:
            diffs.append(diff_text)

    locations.sort()
    return PatchResult(
        patched_files=patched_files,
        unified_diff="".join(diffs),
        patched_locations=tuple(locations),
    )
