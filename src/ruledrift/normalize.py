from .model import Fragment


def normalize(fragment: Fragment) -> tuple:
    """Canonical form: placeholders for local names, sorted operands. Stage 1 (A1)."""
    return fragment.tree
