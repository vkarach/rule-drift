"""Code statistics for `check --verbose`: what the checked files contain. Not part of report.json."""
from collections import Counter
from pathlib import Path

from .config import Config
from .parsing import EXTENSIONS, parse
from .source import discover

# tree-sitter node types per counted kind
_KINDS: dict[str, dict[str, tuple[str, ...]]] = {
    "python": {
        "functions": ("function_definition", "lambda"),
        "classes": ("class_definition",),
        "loops": ("for_statement", "while_statement", "for_in_clause"),
        "branches": ("if_statement", "elif_clause", "conditional_expression", "if_clause"),
        "calls": ("call",),
    },
    "javascript": {
        "functions": ("function_declaration", "function_expression", "arrow_function", "method_definition",
                      "generator_function_declaration"),
        "classes": ("class_declaration", "class"),
        "loops": ("for_statement", "for_in_statement", "while_statement", "do_statement"),
        "branches": ("if_statement", "ternary_expression"),
        "calls": ("call_expression",),
    },
}
ORDER = ("files", "lines", "functions", "classes", "loops", "branches", "variables", "calls")


def collect(root: Path, config: Config) -> Counter:
    """Counts over every file `check` reads; unreadable files are already reported by the check."""
    total: Counter = Counter()
    for _, path in discover(root, config.include, config.exclude):
        try:
            source = path.read_bytes()
        except OSError:
            continue
        language = EXTENSIONS[path.suffix]
        total["files"] += 1
        total[language] += 1
        total["lines"] += source.count(b"\n") + (not source.endswith(b"\n") and bool(source))
        by_type = Counter()
        names: set[str] = set()
        stack = [parse(language, source).root_node]
        while stack:
            node = stack.pop()
            by_type[node.type] += 1
            target = _assigned(language, node)
            if target is not None and target.type == "identifier":
                names.add(target.text.decode())
            stack.extend(node.children)
        for kind, types in _KINDS[language].items():
            total[kind] += sum(by_type[t] for t in types)
        total["variables"] += len(names)  # distinct assigned names per file
    return total


def _assigned(language: str, node):
    if language == "python" and node.type in ("assignment", "augmented_assignment"):
        return node.child_by_field_name("left")
    if language == "javascript" and node.type == "variable_declarator":
        return node.child_by_field_name("name")
    if language == "javascript" and node.type == "assignment_expression":
        return node.child_by_field_name("left")
    return None


def rows(total: Counter) -> list[tuple[str, str]]:
    """(label, value) pairs for the console."""
    langs = ", ".join(f"{lang} {total[lang]}" for lang in ("python", "javascript") if total[lang])
    return [("files", f"{total['files']}" + (f" ({langs})" if langs else ""))] + [
        (kind, str(total[kind])) for kind in ORDER[1:]]


if __name__ == "__main__":  # self-check: python -m ruledrift.stats
    import tempfile

    from .config import load

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        (d / "a.py").write_text("def f(x):\n    y = 1\n    for i in x:\n        if i:\n            y += g(i)\n    return y\n")
        (d / "b.js").write_text("const z = (a) => a ? 1 : 2;\nwhile (z(1)) { let w = 0; }\n")
        got = collect(d, load(d, None))
        assert got["files"] == 2 and got["python"] == 1 and got["javascript"] == 1, got
        assert got["functions"] == 2 and got["loops"] == 2 and got["branches"] == 2, got
        assert got["variables"] == 3 and got["calls"] == 2 and got["lines"] == 8, got
        print("ok", dict(got))
