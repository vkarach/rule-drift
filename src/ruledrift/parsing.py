from tree_sitter import Language, Parser, Tree

import tree_sitter_javascript
import tree_sitter_python

LANGUAGES: dict[str, Language] = {
    "python": Language(tree_sitter_python.language()),
    "javascript": Language(tree_sitter_javascript.language()),
}
EXTENSIONS: dict[str, str] = {".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript"}


def parse(language: str, source: bytes) -> Tree:
    return Parser(LANGUAGES[language]).parse(source)
