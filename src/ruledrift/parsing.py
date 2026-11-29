from tree_sitter import Language, Parser, Query, QueryCursor, Tree

import tree_sitter_javascript
import tree_sitter_python

LANGUAGES: dict[str, Language] = {
    "python": Language(tree_sitter_python.language()),
    "javascript": Language(tree_sitter_javascript.language()),
}
EXTENSIONS: dict[str, str] = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
}
_CONTEXT_ERRORS = {
    "python": Query(LANGUAGES["python"], "(module (return_statement) @error)"),
    "javascript": Query(
        LANGUAGES["javascript"],
        '(lexical_declaration kind: "const" (variable_declarator !value) @error)',
    ),
}


def parse(language: str, source: bytes) -> Tree:
    return Parser(LANGUAGES[language]).parse(source)


def has_syntax_error(language: str, tree: Tree) -> bool:
    root = tree.root_node
    return root.has_error or bool(QueryCursor(_CONTEXT_ERRORS[language]).captures(root))
