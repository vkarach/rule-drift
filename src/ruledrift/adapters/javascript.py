from collections.abc import Iterator
from math import isfinite
from typing import Literal

from tree_sitter import Node, Tree

from ..model import Fragment, Location
from ._syntax import guard_group
from ._syntax import source_text as _text
from ._syntax import unwrap_parentheses as _unwrap
from ._syntax import walk

_FUNCTIONS = frozenset({
    "arrow_function", "function_declaration", "function_expression",
    "generator_function", "generator_function_declaration", "method_definition",
})
_CHAIN_NODES = {"call_expression", "member_expression", "subscript_expression"}
_CONDITION_NODES = _CHAIN_NODES | {"identifier"}
_PATTERNS = {"array_pattern", "formal_parameters", "object_pattern", "rest_pattern"}
_LOGICAL = {"&&": "and", "||": "or"}
_COMPARISONS = {"===": "==", "!==": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}
_PREDICATES = {"==", "!=", "in", "instanceof"}


def extract(file: str, tree: Tree, source: bytes) -> list[Fragment]:
    """Extract JavaScript arrow, return, and guard conditions in source order."""
    fragments: list[Fragment] = []
    scope_names: dict[Node, set[str]] = {}
    grouped_guards: set[Node] = set()
    for node in walk(tree.root_node):
        if node.type not in {"if_statement", "arrow_function", "return_statement"}:
            continue
        if node in grouped_guards:
            grouped_guards.remove(node)
            continue
        scope = node if node.type == "arrow_function" else _enclosing_function(node)
        if scope is None:
            continue
        form: Literal["accept", "reject"] = "accept"
        if node.type == "if_statement":
            group = guard_group(node, source, grouped_guards, _guard)
            if group is None:
                continue
            expressions, outcome = group
            form = "accept" if outcome == "true" else "reject"
        else:
            expression = node.child_by_field_name("body") if node.type == "arrow_function" else _first_child(node)
            if expression is None or expression.has_error or not _is_condition(_unwrap(expression)):
                continue
            expressions = [expression]

        first, last = expressions[0], expressions[-1]
        bindings: dict[str, str] = {}
        local_names = _local_names(first, scope, source, scope_names)
        terms = [_condition_tree(expression, source, local_names, bindings) for expression in expressions]
        condition = terms[0] if len(terms) == 1 else ("or", *terms)
        if isinstance(condition, str):
            condition = ("name", condition)
        fragments.append(Fragment(
            language="javascript",
            loc=Location(file, first.start_point.row + 1, last.end_point.row + 1),
            span=(last.start_byte, last.end_byte),
            symbol=_function_name(scope, source),
            form=form,
            tree=condition,
            bindings=tuple((placeholder, name) for name, placeholder in bindings.items()),
            text=" || ".join(_text(expression, source) for expression in expressions),
        ))
    return fragments


def _first_child(node: Node) -> Node | None:
    return next((child for child in node.named_children if not child.is_extra), None)


def _guard(node: Node, source: bytes) -> tuple[Node, str] | None:
    if node.type != "if_statement" or node.has_error or node.child_by_field_name("alternative") is not None:
        return None
    if node.parent is None or node.parent.type != "statement_block":
        return None
    header = node.child_by_field_name("condition")
    statement = node.child_by_field_name("consequence")
    if header is None or statement is None:
        return None
    condition = _first_child(header)
    if condition is None:
        return None
    if statement.type == "statement_block":
        statements = [child for child in statement.named_children if not child.is_extra]
        if len(statements) != 1:
            return None
        statement = statements[0]
    value = _first_child(statement)
    if value is None:
        return None
    value = _unwrap(value)
    if statement.type == "return_statement" and value.type in {"false", "null", "true"}:
        return condition, value.type
    if statement.type == "throw_statement":
        return condition, "throw " + _text(value, source)
    return None


def _is_condition(node: Node) -> bool:
    if node.type in _CONDITION_NODES:
        return True
    operator = node.child_by_field_name("operator")
    if node.type == "unary_expression" and operator is not None:
        return operator.type == "!"
    return node.type == "binary_expression" and operator is not None and (
        operator.type in _LOGICAL or operator.type in _COMPARISONS or operator.type in _PREDICATES
    )


def _enclosing_function(node: Node) -> Node | None:
    scope = node.parent
    while scope is not None and scope.type != "class_static_block":
        if scope.type in _FUNCTIONS:
            return scope
        scope = scope.parent
    return None


def _function_name(scope: Node, source: bytes) -> str:
    name = scope.child_by_field_name("name")
    if name is None:
        value, parent = scope, scope.parent
        while parent is not None and parent.type == "parenthesized_expression":
            value, parent = parent, parent.parent
        if parent is not None:
            if parent.child_by_field_name("value") == value:
                name = parent.child_by_field_name("key") or parent.child_by_field_name("name")
            elif parent.type == "assignment_expression" and parent.child_by_field_name("right") == value:
                name = parent.child_by_field_name("left")
    if name is not None and name.type == "computed_property_name":
        key = next((child for child in name.named_children if not child.is_extra), None)
        if key is not None and key.type == "string":
            name = key
    if name is not None and (value := _static_string(name, source)) is not None:
        return value
    return _text(name, source)


def _local_names(
    expression: Node, function: Node, source: bytes, cached_names: dict[Node, set[str]],
) -> set[str]:
    if function not in cached_names:
        parameters = function.child_by_field_name("parameters") or function.child_by_field_name("parameter")
        names = set(_bound_names(parameters, source))
        body = function.child_by_field_name("body")
        if body is not None and body.type == "statement_block":
            for node in walk(body, stop_at=_FUNCTIONS | {"class_static_block"}):
                if node.type == "variable_declaration":
                    names.update(_declaration_names(node, source))
        cached_names[function] = names

    names = cached_names[function].copy()
    parent = expression.parent
    while parent is not None and parent != function:
        if parent.type == "statement_block":
            if parent not in cached_names:
                cached_names[parent] = {
                    name
                    for child in parent.named_children
                    if child.type == "lexical_declaration"
                    for name in _declaration_names(child, source)
                }
            names.update(cached_names[parent])
        parent = parent.parent
    return names


def _declaration_names(declaration: Node, source: bytes) -> Iterator[str]:
    for child in declaration.named_children:
        if child.type == "variable_declarator":
            yield from _bound_names(child.child_by_field_name("name"), source)


def _bound_names(node: Node | None, source: bytes) -> Iterator[str]:
    if node is None:
        return
    if node.type in {"identifier", "shorthand_property_identifier_pattern"}:
        yield _text(node, source)
    elif node.type in {"assignment_pattern", "object_assignment_pattern"}:
        yield from _bound_names(node.child_by_field_name("left"), source)
    elif node.type == "pair_pattern":
        yield from _bound_names(node.child_by_field_name("value"), source)
    elif node.type in _PATTERNS:
        for child in node.named_children:
            yield from _bound_names(child, source)


def _condition_tree(
    node: Node, source: bytes, local_names: set[str], bindings: dict[str, str],
) -> tuple | str:
    def term(child: Node) -> tuple | str:
        return _condition_tree(child, source, local_names, bindings)

    def chain_base(child: Node) -> tuple | str:
        inner = _unwrap(child)
        value = term(inner)
        # Parentheses stop optional chaining from short-circuiting later accesses.
        if child != inner and _is_optional_chain(inner):
            return ("group", value)
        return value

    node = _unwrap(node)
    if node.type == "identifier":
        name = _text(node, source)
        return bindings.setdefault(name, f"${len(bindings)}") if name in local_names else ("global", name)
    if node.type == "binary_expression":
        operator = node.child_by_field_name("operator").type
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        if operator in _LOGICAL:
            return (_LOGICAL[operator], term(left), term(right))
        if operator in {"!=", "!=="}:
            null_on_left = _unwrap(left).type == "null"
            if null_on_left or _unwrap(right).type == "null":
                if null_on_left:
                    left, right = right, left
                # Only loose inequality excludes both null and undefined.
                tag = "cmp" if operator == "!=" else "predicate"
                return (tag, operator, term(left), term(right))
        if operator in _COMPARISONS:
            return ("cmp", _COMPARISONS[operator], term(left), term(right))
        if operator in _PREDICATES:
            return ("predicate", operator, term(left), term(right))
    if node.type == "unary_expression":
        operator = node.child_by_field_name("operator").type
        argument = node.child_by_field_name("argument")
        if operator == "!":
            return ("not", term(argument))
        if operator in {"+", "-"} and argument.type == "number":
            number = _number_literal(operator + _text(argument, source))
            if number is not None:
                return number
    if node.type in _CHAIN_NODES:
        optional = "optional_" if node.child_by_field_name("optional_chain") is not None else ""
        if node.type == "member_expression":
            obj = chain_base(node.child_by_field_name("object"))
            return (optional + "attr", obj, _text(node.child_by_field_name("property"), source))
        if node.type == "subscript_expression":
            obj = chain_base(node.child_by_field_name("object"))
            index = node.child_by_field_name("index")
            if (key := _static_string(index, source)) is not None:
                return (optional + "attr", obj, key)
            return (optional + "subscript", obj, term(index))
        callee = node.child_by_field_name("function")
        function = _text(callee, source) if callee.type == "identifier" else chain_base(callee)
        arguments = node.child_by_field_name("arguments")
        if arguments.type == "arguments":
            return (optional + "call", function, *(term(child) for child in arguments.named_children if not child.is_extra))
        return (optional + "call", function, term(arguments))
    if node.type == "number" and (number := _number_literal(_text(node, source))) is not None:
        return number
    if node.type in {"true", "false"}:
        return ("lit", "bool", node.type == "true")
    if node.type == "null":
        return ("lit", "null", None)
    if node.type == "string" and (value := _static_string(node, source)) is not None:
        return ("lit", "str", value)
    return ("expr", _text(node, source))


def _is_optional_chain(node: Node) -> bool:
    while node.type in _CHAIN_NODES:
        if node.child_by_field_name("optional_chain") is not None:
            return True
        field = "function" if node.type == "call_expression" else "object"
        node = node.child_by_field_name(field)
    return False


def _static_string(node: Node, source: bytes) -> str | None:
    if node.type == "string" and all(child.type == "string_fragment" for child in node.named_children):
        return _text(node, source)[1:-1]
    return None


def _number_literal(text: str) -> tuple | None:
    raw = text.replace("_", "")
    digits = raw.lstrip("+-").lower()
    try:
        if digits.startswith(("0x", "0o", "0b")):
            number = float(int(raw, 0))
        elif len(digits) > 1 and digits[0] == "0" and digits[1].isdigit():
            return None  # Legacy leading-zero syntax depends on strict mode.
        else:
            number = float(raw)
    except (ValueError, OverflowError):
        return None
    if not isfinite(number):
        return None
    if number.is_integer():
        return ("lit", "int", int(number))
    return ("lit", "float", number)
