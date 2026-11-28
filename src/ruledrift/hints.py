"""Deterministic one-line remediation hints built from findings (Stage 3 A5).

Strictly template-based (no LLM calls) so every run is byte-reproducible.
"""

from __future__ import annotations

from .model import Fragment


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


def build_hint(
    rule: str,
    fragments: list[Fragment],
    difference: tuple[str, ...],
    touched_mask: list[bool] | None = None,
) -> str:
    """Build a concise, actionable one-line hint for reviewers and AI agents."""
    n = len(fragments)

    # Case 16: when --base marks a newly introduced copy alongside an existing copy,
    # explicitly name the existing location so an AI agent knows what to reuse.
    if touched_mask is not None and any(touched_mask) and not all(touched_mask):
        new_frags = [f for f, t in zip(fragments, touched_mask) if t]
        old_frags = [f for f, t in zip(fragments, touched_mask) if not t]
        new_str = _format_locs(new_frags, max_items=2)
        old_str = _format_locs(old_frags, max_items=2)
        if rule == "RD002":
            diff_s = "; ".join(difference[:2]) if difference else "differing terms"
            return (
                f"Align {new_str} with existing rule at {old_str} ({diff_s}) "
                f"and extract one shared function."
            )
        return (
            f"Extract shared rule from {old_str} and call it from {new_str} "
            f"instead of duplicating the condition."
        )

    symbols = [f.symbol for f in fragments if f.symbol]
    if rule in ("RD001", "RD003"):
        if len(symbols) == n and n <= 4:
            if n == 2:
                names = f"{symbols[0]} and {symbols[1]}"
            else:
                names = f"{', '.join(symbols[:-1])} and {symbols[-1]}"
            return f"Extract the rule into one function and call it from {names}."
        locs = _format_locs(fragments, max_items=3)
        return f"Extract {n} identical rule copies ({locs}) into one shared function."

    # RD002: drift
    locs = _format_locs(fragments, max_items=3)
    diff_s = "; ".join(difference[:2]) if difference else "drifted condition"
    return f"Reconcile drifted rule across {n} locations ({locs}): {diff_s}; then extract one shared function."
