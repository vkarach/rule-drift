from typing import NamedTuple

from tree_sitter import Node

from ._syntax import source_text as _text
from ._syntax import unwrap_parentheses as _unwrap
from ._syntax import walk

_FUNCTIONS = frozenset({"function_definition", "lambda"})
_OWN_SCOPES = _FUNCTIONS | {"class_definition"}
_LOOPS = {"for_statement", "while_statement"}
_STORES = {"attribute", "subscript"}
_CONSTANTS = {"false", "float", "integer", "string", "true"}


class _Binding(NamedTuple):
    at: int | None
    statement: Node | None = None
    value: Node | None = None


_OPAQUE = _Binding(None)


class Values:
    def __init__(self, root: Node, source: bytes):
        self._source = source
        self._functions: dict[Node, tuple[dict[str, list], list[tuple[str, int]]]] = {}
        self._constants = self._module_constants(root)
        self.inlined: dict[Node, Node] = {}  # name uses that stand for the value assigned between two guards

    def constant(self, name: str) -> Node | None:
        return self._constants.get(name)

    def local(self, use: Node) -> Node | None:
        # only a single plain assignment that always runs first and stays unchanged counts
        name = _text(use, self._source)
        scope = use.parent
        while scope is not None:
            if scope.type in _FUNCTIONS:
                bindings, changes = self._analyze(scope)
                if name in bindings:
                    return self._dominating(use, bindings[name], bindings, changes)
            scope = scope.parent
        return None

    def _dominating(self, use: Node, sites: list, bindings: dict, changes: list) -> Node | None:
        if len(sites) != 1 or sites[0].value is None:
            return None
        statement, value = sites[0].statement, sites[0].value
        if statement.end_byte > use.start_byte or value.has_error:
            return None
        end = use.start_byte
        node = use.parent
        while node is not None and node != statement.parent:
            # a later change inside a shared loop reaches the use on the next iteration
            if node.type in _LOOPS:
                end = max(end, node.end_byte)
            node = node.parent
        if node is None:
            return None
        sources = {_text(n, self._source) for n in walk(value) if n.type == "identifier"}
        for source in sources:
            for site in bindings.get(source, ()):
                if site.at is not None and statement.end_byte <= site.at < end:
                    return None
        if any(root in sources and statement.end_byte <= at < end for root, at in changes):
            return None
        return value

    def _analyze(self, scope: Node) -> tuple[dict[str, list], list[tuple[str, int]]]:
        if scope in self._functions:
            return self._functions[scope]
        bindings: dict[str, list] = {}
        changes: list[tuple[str, int]] = []
        parameters = scope.child_by_field_name("parameters")
        if parameters is not None:
            for node in walk(parameters):
                # a parameter has a value of its own, so a later assignment is never the only one
                if node.type == "identifier":
                    bindings.setdefault(_text(node, self._source), []).append(_OPAQUE)
        body = scope.child_by_field_name("body")
        for node in walk(body, stop_at=_OWN_SCOPES) if body is not None else ():
            if node.type in {"assignment", "augmented_assignment", "for_statement", "named_expression", "as_pattern"}:
                self._record(node, bindings, changes)
            elif node.type == "delete_statement":
                changes.extend((root, node.start_byte) for child in node.named_children if (root := self._root(child)))
        for node in walk(scope):
            if node.type in {"global_statement", "nonlocal_statement"}:
                for child in node.named_children:
                    bindings.setdefault(_text(child, self._source), []).append(_OPAQUE)
        self._functions[scope] = bindings, changes
        return bindings, changes

    def _record(self, node: Node, bindings: dict, changes: list) -> None:
        if node.type == "as_pattern":
            target, value = node.child_by_field_name("alias"), None
        elif node.type == "named_expression":
            target, value = node.child_by_field_name("name"), None
        else:
            target = node.child_by_field_name("left")
            value = node.child_by_field_name("right") if node.type == "assignment" else None
        statement = node.parent
        plain = statement is not None and statement.type == "expression_statement"
        pairs = [(target, value)]
        if target is not None and value is not None and target.type == "pattern_list" and value.type == "expression_list":
            if len(target.named_children) == len(value.named_children):
                pairs = list(zip(target.named_children, value.named_children))
        for left, right in pairs:
            if left is None:
                continue
            if left.type == "identifier":
                site = _Binding(node.start_byte, statement, right if plain else None)
                bindings.setdefault(_text(left, self._source), []).append(site)
            elif left.type in _STORES:
                if root := self._root(left):
                    changes.append((root, node.start_byte))
            else:
                for child in walk(left):
                    if child.type == "identifier":
                        bindings.setdefault(_text(child, self._source), []).append(_Binding(node.start_byte))

    def _root(self, node: Node) -> str | None:
        node = _unwrap(node)
        while node is not None and node.type in _STORES:
            node = node.child_by_field_name("object" if node.type == "attribute" else "value")
        return _text(node, self._source) if node is not None and node.type == "identifier" else None

    def _module_constants(self, root: Node) -> dict[str, Node]:
        bindings: dict[str, list] = {}
        for node in walk(root, stop_at=_OWN_SCOPES):
            if node.type in {"assignment", "augmented_assignment", "for_statement", "named_expression", "as_pattern"}:
                self._record(node, bindings, [])
        for node in walk(root):
            if node.type == "global_statement":
                for child in node.named_children:
                    bindings.setdefault(_text(child, self._source), []).append(_OPAQUE)
        constants = {}
        for name, sites in bindings.items():
            if name.isupper() and len(sites) == 1 and sites[0].value is not None:
                statement, value = sites[0].statement, sites[0].value
                if statement.parent == root and value.type in _CONSTANTS:
                    constants[name] = value
        return constants
