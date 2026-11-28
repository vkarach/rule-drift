from ..model import Fragment
from . import javascript, python

ADAPTERS = {"python": python.extract, "javascript": javascript.extract}


def extract(language: str, file: str, tree, source: bytes, notes: list[str] | None = None) -> list[Fragment]:
    adapter = ADAPTERS.get(language)
    return adapter(file, tree, source, notes=notes) if adapter else []
