from ast import literal_eval
from collections.abc import Iterator
from math import isfinite

from tree_sitter import Node, Tree

from ..model import Fragment, Location

_CONDITIONS = {
    "attribute", "boolean_operator", "call", "comparison_operator", "identifier", "not_operator",
}
_LITERALS = {"false", "float", "integer", "none", "string", "true"}
_COMPARISON_OPERATORS = {"==", "!=", "<", "<=", ">", ">="}
_SCOPES = frozenset({
    "class_definition", "dictionary_comprehension", "function_definition",
    "generator_expression", "lambda", "list_comprehension", "set_comprehension",
})
_TARGET_PATTERNS = {
    "dictionary_splat_pattern", "list_pattern", "list_splat_pattern", "pattern_list", "tuple_pattern",
}


def extract(file: str, tree: Tree, source: bytes) -> list[Fragment]:
    """Extract Python return conditions and lambda bodies in source order."""
    fragments: list[Fragment] = []
    locals_by_scope: dict[Node, set[str]] = {}
    for node in _walk(tree.root_node):
        if node.type == "return_statement":
            scope = _enclosing_function(node)
            expression = next((child for child in node.named_children if not child.is_extra), None)
            if scope is None or expression is None:
                continue
            symbol = _text(scope.child_by_field_name("name"), source)
        elif node.type == "lambda":
            scope = node
            expression = node.child_by_field_name("body")
            if expression is None:
                continue
            symbol = _lambda_symbol(node, source)
        else:
            continue

        if expression.has_error or _unwrap(expression).type not in _CONDITIONS:
            continue
        if scope not in locals_by_scope:
            locals_by_scope[scope] = _local_names(scope, source)
        bindings: dict[str, str] = {}
        condition = _condition_tree(expression, source, locals_by_scope[scope], bindings)
        if isinstance(condition, str):
            condition = ("name", condition)
        fragments.append(
            Fragment(
                language="python",
                loc=Location(file, expression.start_point.row + 1, expression.end_point.row + 1),
                span=(expression.start_byte, expression.end_byte),
                symbol=symbol,
                form="accept",
                tree=condition,
                bindings=tuple((placeholder, name) for name, placeholder in bindings.items()),
                text=_text(expression, source),
            )
        )
    return fragments


def _walk(root: Node, *, stop_at: frozenset[str] = frozenset()) -> Iterator[Node]:
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type not in stop_at and not node.is_extra:
            yield node
            pending.extend(reversed(node.named_children))


def _enclosing_function(node: Node) -> Node | None:
    parent = node.parent
    while parent is not None:
        if parent.type == "function_definition":
            return parent
        if parent.type == "class_definition":
            break
        parent = parent.parent
    return None


def _lambda_symbol(node: Node, source: bytes) -> str:
    parent = node.parent
    while parent is not None and parent.type == "parenthesized_expression":
        node, parent = parent, parent.parent
    if parent is not None and parent.type == "pair" and parent.child_by_field_name("value") == node:
        key = parent.child_by_field_name("key")
        if key is not None and key.type == "string":
            value = _string_value(key, source)
            if value is not None:
                return value
        return _text(key, source)
    return ""


def _local_names(scope: Node, source: bytes) -> set[str]:
    names: set[str] = set()
    external_names: set[str] = set()
    parameters = scope.child_by_field_name("parameters")
    if parameters is not None:
        for parameter in parameters.named_children:
            if parameter.type in {"default_parameter", "typed_default_parameter"}:
                parameter = parameter.child_by_field_name("name")
            elif parameter.type == "typed_parameter":
                parameter = parameter.named_children[0]
            names.update(_bound_names(parameter, source))
    body = scope.child_by_field_name("body")
    if scope.type == "function_definition" and body is not None:
        for node in _walk(body, stop_at=_SCOPES):
            if node.type in {"assignment", "augmented_assignment", "for_statement"}:
                names.update(_bound_names(node.child_by_field_name("left"), source))
            elif node.type == "named_expression":
                names.update(_bound_names(node.child_by_field_name("name"), source))
            elif node.type in {"global_statement", "nonlocal_statement"}:
                external_names.update(_text(child, source) for child in node.named_children)
    return names - external_names


def _bound_names(target: Node | None, source: bytes) -> Iterator[str]:
    if target is None:
        return
    if target.type == "identifier":
        yield _text(target, source)
    elif target.type in _TARGET_PATTERNS:
        for child in target.named_children:
            yield from _bound_names(child, source)


def _unwrap(node: Node) -> Node:
    while node.type == "parenthesized_expression":
        inner = next((child for child in node.named_children if not child.is_extra), None)
        if inner is None:
            break
        node = inner
    return node


def _condition_tree(
    node: Node, source: bytes, local_names: set[str], bindings: dict[str, str],
) -> tuple | str:
    def term(child: Node) -> tuple | str:
        return _condition_tree(child, source, local_names, bindings)

    node = _unwrap(node)
    if node.type == "identifier":
        name = _text(node, source)
        if name in local_names:
            return bindings.setdefault(name, f"${len(bindings)}")
        return ("global", name)
    if node.type == "attribute":
        return ("attr", term(node.child_by_field_name("object")), _text(node.child_by_field_name("attribute"), source))
    if node.type == "boolean_operator":
        operator = node.child_by_field_name("operator").type
        return (operator, term(node.child_by_field_name("left")), term(node.child_by_field_name("right")))
    if node.type == "not_operator":
        return ("not", term(node.child_by_field_name("argument")))
    if node.type == "comparison_operator":
        operands = [term(child) for child in node.named_children if not child.is_extra]
        operators = node.children_by_field_name("operators")
        comparisons = tuple(
            ("cmp" if operator.type in _COMPARISON_OPERATORS else "predicate", operator.type, left, right)
            for operator, (left, right) in zip(operators, zip(operands, operands[1:]), strict=True)
        )
        return comparisons[0] if len(comparisons) == 1 else ("and", *comparisons)
    if node.type == "call":
        callee = node.child_by_field_name("function")
        function = _text(callee, source) if callee.type == "identifier" else term(callee)
        arguments = node.child_by_field_name("arguments")
        if arguments.type == "argument_list":
            return ("call", function, *(term(child) for child in arguments.named_children if not child.is_extra))
        return ("call", function, term(arguments))
    if node.type == "keyword_argument":
        name = _text(node.child_by_field_name("name"), source)
        return ("keyword", name, term(node.child_by_field_name("value")))
    if node.type in _LITERALS or node.type == "unary_operator":
        return _literal(node, source)
    # Keep unsupported terms intact so a supported surrounding condition still reaches the detector.
    return ("expr", _text(node, source))


def _string_value(node: Node, source: bytes) -> str | None:
    try:
        value = literal_eval(_text(node, source))
        if isinstance(value, str):
            value.encode("utf-8")
            return value
    except (SyntaxError, ValueError):
        pass
    return None


def _literal(node: Node, source: bytes) -> tuple:
    text = _text(node, source)
    if node.type == "string":
        value = _string_value(node, source)
        return ("lit", "str", value) if value is not None else ("expr", text)
    try:
        value = literal_eval(text)
    except (SyntaxError, ValueError):
        return ("expr", text)
    if value is None:
        return ("lit", "null", None)
    if isinstance(value, bool):
        return ("lit", "bool", value)
    if isinstance(value, int):
        return ("lit", "int", value)
    if isinstance(value, float) and isfinite(value):
        return ("lit", "float", value)
    return ("expr", text)


def _text(node: Node | None, source: bytes) -> str:
    if node is None:
        return ""
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")
