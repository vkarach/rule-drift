from ..model import Fragment
from . import javascript, python

ADAPTERS = {"python": python.extract, "javascript": javascript.extract}


def extract(language: str, file: str, tree, source: bytes) -> list[Fragment]:
    adapter = ADAPTERS.get(language)
    return adapter(file, tree, source) if adapter else []
