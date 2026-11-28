from pathlib import Path

from .parsing import EXTENSIONS


def discover(root: Path, exclude: tuple[str, ...]) -> list[Path]:
    """Source files under root, sorted for a stable order."""
    if root.is_file():
        return [root]
    return sorted(
        p for p in root.rglob("*")
        if p.is_file() and p.suffix in EXTENSIONS and not set(p.relative_to(root).parts) & set(exclude)
    )
