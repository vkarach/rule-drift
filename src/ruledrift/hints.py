"""Deterministic one-line remediation hints built from findings (Stage 3 A5).

Strictly template-based (no LLM calls) so every run is byte-reproducible.
Hints stay short and actionable without repeating `Finding.difference`.
"""

from __future__ import annotations

import re

from .model import Fragment

_MISSING_TERM_RE = re.compile(r"^missing term: (.+?)(?: \(absent in ([^;]+);.*)?$")


def _format_loc(frag: Fragment) -> str:
    base = f"{frag.loc.file}:{frag.loc.start_line}"
    if frag.symbol:
        return f"{base} ({frag.symbol})"
    return base


def _format_locs(frags: list[Fragment], max_items: int = 3) -> str:
    shown = [_format_loc(f) for f in frags[:max_items]]
    extra = len(frags) - len(shown)
    if extra > 0:
        shown.append(f"+{extra} more")
    return ", ".join(shown)


def _target_names(fragments: list[Fragment]) -> str:
    n = len(fragments)
    symbols = [f.symbol for f in fragments if f.symbol]
    if len(symbols) == n and len(set(symbols)) == n and n <= 4:
        if n == 2:
            return f"{symbols[0]} and {symbols[1]}"
        return f"{', '.join(symbols[:-1])} and {symbols[-1]}"
    return _format_locs(fragments, max_items=3)


def build_hint(
    rule: str,
    fragments: list[Fragment],
    difference: tuple[str, ...],
    touched_mask: list[bool] | None = None,
) -> str:
    """Build a short, actionable one-line hint without repeating `difference`."""
    n = len(fragments)

    # Case 16: when --base marks a newly introduced copy alongside an existing copy,
    # explicitly name the existing location so an AI agent knows what to reuse.
    if touched_mask is not None and any(touched_mask) and not all(touched_mask):
        new_frags = [f for f, t in zip(fragments, touched_mask) if t]
        old_frags = [f for f, t in zip(fragments, touched_mask) if not t]
        new_str = _format_locs(new_frags, max_items=2)
        old_str = _format_locs(old_frags, max_items=2)
        if rule == "RD002":
            return f"Align {new_str} with existing rule at {old_str} and extract one shared function."
        return (
            f"Extract shared rule from {old_str} and call it from {new_str} "
            f"instead of duplicating the condition."
        )

    if rule in ("RD001", "RD003"):
        symbols = [f.symbol for f in fragments if f.symbol]
        if len(symbols) == n and len(set(symbols)) == n and n <= 4:
            names = f"{symbols[0]} and {symbols[1]}" if n == 2 else f"{', '.join(symbols[:-1])} and {symbols[-1]}"
            return f"Extract the rule into one function and call it from {names}."
        locs = _format_locs(fragments, max_items=3)
        return f"Extract {n} identical rule copies ({locs}) into one shared function."

    # RD002: concise drift remediation without dumping difference/witness again
    headline = difference[0] if difference else ""
    if m := _MISSING_TERM_RE.match(headline):
        term, absent = m.group(1), m.group(2)
        term_desc = f"missing '{term}'" if len(term) <= 36 else "the missing condition"
        if absent and "," not in absent:
            return f"Add {term_desc} to {absent} and extract one shared function."
        if len(term) <= 36:
            return f"Align '{term}' across {_target_names(fragments)} and extract one shared function."
        return f"Align the missing condition across {_target_names(fragments)} and extract one shared function."

    if headline.startswith("comparison differs:"):
        return f"Align the differing comparison across {_target_names(fragments)} and extract one shared function."

    return f"Reconcile the drifted condition across {_target_names(fragments)} and extract one shared function."
