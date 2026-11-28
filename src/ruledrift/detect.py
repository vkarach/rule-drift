from .model import Finding, Fragment


def detect(fragments: list[Fragment], min_terms: int) -> list[Finding]:
    """Group duplicates and find drift. Stage 1 (A2), stage 2 (A3, A4)."""
    return []
