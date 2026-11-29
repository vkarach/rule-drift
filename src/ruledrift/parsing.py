from tree_sitter import Language, Parser, Query, QueryCursor, Tree

import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript

LANGUAGES: dict[str, Language] = {
    "python": Language(tree_sitter_python.language()),
    "javascript": Language(tree_sitter_javascript.language()),
    "typescript": Language(tree_sitter_typescript.language_typescript()),
    "tsx": Language(tree_sitter_typescript.language_tsx()),
}
EXTENSIONS: dict[str, str] = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "tsx",
}
_CONTEXT_ERRORS = {
    "python": Query(LANGUAGES["python"], "(module (return_statement) @error)"),
    "javascript": Query(
        LANGUAGES["javascript"],
        '(lexical_declaration kind: "const" (variable_declarator !value) @error)',
    ),
}


_NON_NULL = {
    language: Query(LANGUAGES[language], '(non_null_expression "!" @mark)') for language in ("typescript", "tsx")
}


def parse(language: str, source: bytes) -> Tree:
    parser = Parser(LANGUAGES[language])
    tree = parser.parse(source)
    if language in _NON_NULL and (marks := QueryCursor(_NON_NULL[language]).captures(tree.root_node)):
        # the grammar reads `a && b!.c` as `(a && b)!.c`; the mark changes nothing at run time and offsets stay
        blanked = bytearray(source)
        for mark in marks["mark"]:
            blanked[mark.start_byte] = ord(" ")
        tree = parser.parse(bytes(blanked))
    return tree


def has_syntax_error(language: str, tree: Tree) -> bool:
    root = tree.root_node
    query = _CONTEXT_ERRORS.get(language)  # TypeScript allows a const without a value in declarations
    return root.has_error or query is not None and bool(QueryCursor(query).captures(root))
