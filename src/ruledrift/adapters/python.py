from ast import literal_eval
from collections.abc import Iterator
from math import isfinite
from typing import Literal

from tree_sitter import Node, Tree

from ..model import Fragment, Location
from ._syntax import boolean_operands, guard_group, if_context, syntax_tokens
from ._syntax import source_text as _text
from ._syntax import unwrap_parentheses as _unwrap
from ._syntax import walk as _walk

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
    "as_pattern_target", "dictionary_splat_pattern", "list_pattern", "list_splat_pattern", "pattern_list", "tuple_pattern",
}


def extract(file: str, tree: Tree, source: bytes) -> list[Fragment]:
    """Extract Python return, lambda, and reject guard conditions in source order."""
    fragments: list[Fragment] = []
    locals_by_scope: dict[Node, set[str]] = {}
    grouped_guards: set[Node] = set()
    for node in _walk(tree.root_node):
        form: Literal["accept", "reject"] = "accept"
        context = []
        if node.type in {"return_statement", "if_statement"}:
            if node in grouped_guards:
                grouped_guards.remove(node)
                continue
            scope = _enclosing_function(node)
            if scope is None:
                continue
            symbol = _text(scope.child_by_field_name("name"), source)
            if node.type == "if_statement":
                context = if_context(node, scope)
                if context is None:
                    continue
                group = guard_group(node, source, grouped_guards, _guard)
                if group is None:
                    continue
                expressions, outcome = group
                form = "accept" if outcome == "true" else "reject"
            else:
                expressions = _accept_condition(_return_value(node))
        elif node.type == "lambda":
            scope = node
            expressions = _accept_condition(node.child_by_field_name("body"))
            symbol = _lambda_symbol(node, source)
        else:
            continue

        if not expressions:
            continue
        if scope not in locals_by_scope:
            locals_by_scope[scope] = _local_names(scope, source, locals_by_scope)
        bindings: dict[str, str] = {}
        outer = [
            _condition_tree(condition, source, locals_by_scope[scope], bindings)
            for condition, _ in context
        ]
        terms = [_condition_tree(expression, source, locals_by_scope[scope], bindings) for expression in expressions]
        condition = terms[0] if len(terms) == 1 else ("or", *terms)
        if outer:
            condition = ("and", *(term if positive else ("not", term) for term, (_, positive) in zip(outer, context)), condition)
        if isinstance(condition, str):
            condition = ("name", condition)
        first, last = expressions[0], expressions[-1]
        start = context[0][0] if context else first
        fragments.append(
            Fragment(
                language="python",
                loc=Location(file, start.start_point.row + 1, last.end_point.row + 1),
                span=(last.start_byte, last.end_byte),
                symbol=symbol,
                form=form,
                tree=condition,
                bindings=tuple((placeholder, name) for name, placeholder in bindings.items()),
                text=" or ".join(_text(expression, source) for expression in expressions),
            )
        )
    return fragments


def _return_value(node: Node) -> Node | None:
    return next((child for child in node.named_children if not child.is_extra), None)


def _accept_condition(expression: Node | None) -> tuple[Node, ...]:
    if expression is None or expression.has_error or _unwrap(expression).type not in _CONDITIONS:
        return ()
    return (expression,)


def _guard(node: Node, source: bytes) -> tuple[Node, str | tuple] | None:
    if node.type != "if_statement" or node.has_error or node.child_by_field_name("alternative") is not None:
        return None
    condition = node.child_by_field_name("condition")
    body = node.child_by_field_name("consequence")
    if condition is None or body is None:
        return None
    statements = [child for child in body.named_children if not child.is_extra]
    if len(statements) != 1:
        return None
    statement = statements[0]
    if statement.type == "raise_statement":
        return condition, syntax_tokens(statement, source)
    if statement.type == "return_statement":
        value = _return_value(statement)
        if value is not None and (outcome := _unwrap(value).type) in {"false", "none", "true"}:
            return condition, outcome
    return None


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


def _local_names(scope: Node, source: bytes, cache: dict[Node, set[str]]) -> set[str]:
    if scope in cache:
        return cache[scope]
    child, enclosing = scope, scope.parent
    while enclosing is not None:
        if enclosing.type in {"function_definition", "lambda"} and child == enclosing.child_by_field_name("body"):
            break
        child, enclosing = enclosing, enclosing.parent
    names = _local_names(enclosing, source, cache).copy() if enclosing is not None else set()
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
            elif node.type == "with_item":
                value = node.child_by_field_name("value")
                if value is not None and value.type == "as_pattern":
                    names.update(_bound_names(value.child_by_field_name("alias"), source))
            elif node.type == "global_statement":
                external_names.update(_text(child, source) for child in node.named_children)
    cache[scope] = names - external_names
    return cache[scope]


def _bound_names(target: Node | None, source: bytes) -> Iterator[str]:
    if target is None:
        return
    if target.type == "identifier":
        yield _text(target, source)
    elif target.type in _TARGET_PATTERNS:
        for child in target.named_children:
            yield from _bound_names(child, source)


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
        return (operator, *(term(child) for child in boolean_operands(node, operator)))
    if node.type == "not_operator":
        return ("not", term(node.child_by_field_name("argument")))
    if node.type == "comparison_operator":
        operands = [term(child) for child in node.named_children if not child.is_extra]
        operators = node.children_by_field_name("operators")
        comparisons = tuple(
            _comparison(operator.type, left, right)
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


def _comparison(operator: str, left: tuple | str, right: tuple | str) -> tuple:
    if operator in {"is", "is not"}:
        null = ("lit", "null", None)
        if null in (left, right):
            test = ("null_test", "identity", right if left == null else left)
            return ("not", test) if operator == "is not" else test
    return ("cmp" if operator in _COMPARISON_OPERATORS else "predicate", operator, left, right)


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
