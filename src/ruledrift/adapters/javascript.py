import re
from collections.abc import Iterator
from math import isfinite
from typing import Literal, NamedTuple

from tree_sitter import Node, Tree

from ..model import Fragment, Location
from ._syntax import Exit, boolean_operands, exit_chain, guard_group, if_context, is_answer, syntax_tokens, verdict
from ._syntax import CRITICAL, MAX_NEGATIONS, negation_run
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
_TYPED_PARAMETERS = frozenset({"required_parameter", "optional_parameter"})
_LOGICAL = {"&&": "and", "||": "or"}
_COMPARISONS = {"===": "==", "!==": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}
_PREDICATES = {"==", "!=", "in", "instanceof"}
_CALLS = {"call_expression", "new_expression"}
_ANSWERS = _CALLS | {"array", "false", "null", "number", "object", "string", "template_string", "undefined"}

type _Form = Literal["accept", "reject"]
_ACCEPTED_CASE = "accepted case"  # marks a reject guard that _fragment flips into an accept rule
type _Predicate = tuple[list[Node], _Form, str]
_PLAIN_PATH = re.compile(r"((?:outer\[\d+\]\.)?parameter\[\d+\])((?:\.[^.=\[\]]+)+)")


class _Module(NamedTuple):
    constants: dict[str, tuple]
    names: frozenset[str]


def extract(file: str, tree: Tree, source: bytes, notes: list[str] | None = None) -> list[Fragment]:
    """Extract JavaScript arrow, return, and guard conditions in source order."""
    fragments: list[Fragment] = []
    scope_names: dict[Node, set[str]] = {}
    grouped_guards: set[Node] = set()
    chained: set[Node] = set()
    module = _module(tree.root_node, source)
    for node in walk(tree.root_node):
        if node.type not in {"if_statement", "arrow_function", "return_statement"}:
            continue
        if node in grouped_guards:
            grouped_guards.remove(node)
            continue
        scope = node if node.type == "arrow_function" else _enclosing_function(node)
        if scope is None:
            continue
        context = []
        switch = None
        if node.type == "if_statement":
            context = if_context(node, scope)
            if context is None:
                continue
            switch = _switch_context(node, scope, source)
            if switch is False:
                continue
            found: list[_Predicate] = []
            if (chain := exit_chain(node, source, chained, _refusal, _guard, _succeeds, _defines, {})) is not None:
                found.append((chain, "reject", ""))
            found.extend(_own_predicates(node, source, grouped_guards, switch))
            if not found and node not in chained and notes is not None:
                notes.append(f"{file}:{node.start_point.row + 1}: JavaScript branch has no standalone guard fragment")
        else:
            expression = node.child_by_field_name("body") if node.type == "arrow_function" else _first_child(node)
            found = _value_predicates(expression)

        for expressions, form, decision in found:
            line = node.start_point.row + 1
            run = negation_run([*expressions, *(outer for outer, _ in context)], _negated)
            if run > MAX_NEGATIONS:
                if notes is not None:
                    notes.append(f"{CRITICAL}{file}:{line}: {run} negations in a row (limit {MAX_NEGATIONS}), "
                                 "condition not analysed")
                continue
            try:
                fragments.append(_fragment(
                    file, source, scope, scope_names, module, context, switch, expressions, form, decision,
                ))
            except RecursionError:
                if notes is not None:
                    notes.append(f"{CRITICAL}{file}:{line}: condition nested too deeply, not analysed")
    return fragments


def _negated(node: Node) -> Node | None:
    operator = node.child_by_field_name("operator") if node.type == "unary_expression" else None
    return node.child_by_field_name("argument") if operator is not None and operator.type == "!" else None


def _own_predicates(
    node: Node, source: bytes, grouped_guards: set[Node], switch: tuple[Node, Node] | None,
) -> list[_Predicate]:
    if (group := guard_group(node, source, grouped_guards, _guard, _defines, {})) is not None:
        # `case X: if (bad) return false; return true;` accepts exactly when X holds and no guard fires.
        def accepted(expressions: list[Node]) -> bool:
            return switch is not None and group[1] == "false" and _returns_true_next(expressions[-1])

        return [(expressions, "accept" if group[1] == "true" else "reject", _ACCEPTED_CASE if accepted(expressions) else "")
                for expressions in group[0]]
    header = node.child_by_field_name("condition")
    condition = _first_child(header) if header is not None else None
    if condition is None or node.has_error:
        return []
    statements = _body(node.child_by_field_name("consequence"))
    if not statements:
        alternative = node.child_by_field_name("alternative")
        other = _body(_first_child(alternative)) if alternative is not None else []
        acts = any(statement.type == "expression_statement" for statement in other)
        return [([condition], "reject", "else action")] if acts else []
    *prefix, last = statements
    if all(_called(statement) is not None for statement in prefix):
        value = _first_child(last)
        value = _unwrap(value) if value is not None else None
        if last.type == "throw_statement":
            return [([condition], "reject", "")]
        # a call before a bare return is the work itself
        if last.type == "return_statement" and not (prefix and value is None):
            if value is None or value.type in {"false", "null", "undefined"}:
                return [([condition], "reject", "")]
            if value.type == "true":
                return [([condition], "accept", "")]
            if (form := verdict(value, source)) is not None:
                return [([condition], form, "")]
    for statement in statements:
        if statement.type == "expression_statement":
            if (callee := _called(statement)) is None:
                break
            member = callee.child_by_field_name("property")
            return [([condition], "accept", "call " + _text(member or callee, source))]
        if statement.type in {"break_statement", "continue_statement"}:
            return [([condition], "accept", statement.type.removesuffix("_statement"))]
        if statement.type in {"return_statement", "throw_statement"}:
            value = _first_child(statement)
            inner = _unwrap(value) if value is not None else None
            if inner is not None and inner.type in {"number", "string", "false", "null", "true", "undefined"}:
                return [([condition], "accept", "return " + _text(value, source))]
            if inner is not None and inner.type in {"array", "object"}:
                if not any(child.type in _CONDITION_NODES for child in walk(inner)):
                    return [([condition], "accept", "return " + inner.type)]
            break
    return []


def _value_predicates(expression: Node | None) -> list[_Predicate]:
    if expression is None or expression.has_error:
        return []
    inner = _unwrap(expression)
    if inner.type == "ternary_expression":
        test = inner.child_by_field_name("condition")
        yes, no = (inner.child_by_field_name(field).type for field in ("consequence", "alternative"))
        if yes == no and yes in {"false", "true", "null", "undefined"} or not _is_condition(_unwrap(test)):
            return []
        return [([test], "reject" if (yes, no) == ("false", "true") else "accept", "conditional choice")]
    return [([expression], "accept", "")] if _is_condition(inner) else []


def _body(statement: Node | None) -> list[Node]:
    if statement is None:
        return []
    if statement.type != "statement_block":
        return [] if statement.type == "empty_statement" else [statement]
    return [child for child in statement.named_children if not child.is_extra]


def _called(statement: Node) -> Node | None:
    if statement.type != "expression_statement" or (value := _first_child(statement)) is None:
        return None
    if value.type == "await_expression" and (value := _first_child(value)) is None:
        return None
    return value.child_by_field_name("function") if value.type == "call_expression" else None


def _module(root: Node, source: bytes) -> _Module:
    constants, names = {}, set()
    for statement in root.named_children:
        if statement.type == "export_statement":
            statement = statement.child_by_field_name("declaration") or statement
        if statement.type == "import_statement":
            names.update(_text(node, source) for node in walk(statement) if node.type == "identifier")
        elif (name := statement.child_by_field_name("name")) is not None:
            names.add(_text(name, source))
        if statement.type not in {"lexical_declaration", "variable_declaration"}:
            continue
        names.update(_declaration_names(statement, source))
        if _text(statement, source).split(None, 1)[0] != "const":
            continue
        for declarator in statement.named_children:
            if declarator.type != "variable_declarator":
                continue
            name, value = declarator.child_by_field_name("name"), declarator.child_by_field_name("value")
            if name is None or value is None or name.type != "identifier" or not _text(name, source).isupper():
                continue
            if value.type in {"false", "number", "string", "true", "unary_expression"}:
                literal = _condition_tree(value, source, {}, {}, {}, _Module({}, frozenset()))
                if literal[0] == "lit":
                    constants[_text(name, source)] = literal
    return _Module(constants, frozenset(names))


def _fragment(
    file: str, source: bytes, scope: Node, scope_names: dict[Node, set[str]], module: _Module,
    context: list[tuple[Node, bool]], switch: tuple[Node, Node] | None, expressions: list[Node], form: _Form,
    decision: str,
) -> Fragment:
    first, last = expressions[0], expressions[-1]
    bindings: dict[tuple[str, Node | None], str] = {}

    def lower(expression: Node) -> tuple | str:
        local_names, properties = _local_names(expression, source, scope_names)
        return _condition_tree(expression, source, local_names, bindings, properties, module)

    outer = []
    for predicate, positive in context:
        term = lower(predicate)
        outer.append(term if positive else ("not", term))
    if switch is not None:
        selector, value = switch
        outer.append(("cmp", "==", lower(selector), lower(value)))
    terms = [lower(expression) for expression in expressions]
    condition = terms[0] if len(terms) == 1 else ("or", *terms)
    if decision == _ACCEPTED_CASE:
        form, condition, decision = "accept", ("not", condition), ""
    if outer:
        if form == "reject" and decision in {"else action", "conditional choice"}:
            # The editable leaf has negative polarity, but the path is still required.
            condition = ("not", ("and", *outer, ("not", condition)))
        else:
            condition = ("and", *outer, condition)
    if isinstance(condition, str):
        condition = ("name", condition)
    start = min(
        [first, *(predicate for predicate, _ in context), *(switch or ())],
        key=lambda candidate: candidate.start_byte,
    )
    return Fragment(
        language="javascript",
        loc=Location(file, start.start_point.row + 1, last.end_point.row + 1),
        span=(last.start_byte, last.end_byte),
        symbol=_class_prefix(scope, source) + _function_name(scope, source),
        form=form,
        tree=condition,
        # a destructured parameter has no name of its own, so it gets no binding
        bindings=tuple((placeholder, name) for (name, _), placeholder in bindings.items() if not name.startswith("{")),
        text=" || ".join(_text(expression, source) for expression in expressions),
        decision=decision,
    )


def _first_child(node: Node) -> Node | None:
    return next((child for child in node.named_children if not child.is_extra), None)


def _defines(statement: Node, source: bytes) -> tuple[tuple[str, ...], Node] | None:
    # only `const` values are substituted into conditions, so only they may sit between guards
    kind = statement.child_by_field_name("kind") if statement.type == "lexical_declaration" else None
    if kind is None or kind.type != "const" or statement.has_error:
        return None
    declarators = [child for child in statement.named_children if child.type == "variable_declarator"]
    if len(declarators) != 1:
        return None
    name, value = declarators[0].child_by_field_name("name"), declarators[0].child_by_field_name("value")
    if name is None or value is None:
        return None
    return tuple(_bound_names(name, source)), value


def _guard(node: Node, source: bytes) -> tuple[Node, str | tuple] | None:
    if node.type != "if_statement" or node.has_error or node.child_by_field_name("alternative") is not None:
        return None
    if node.parent is None or node.parent.type not in {"statement_block", "switch_case"}:
        return None
    header = node.child_by_field_name("condition")
    statement = node.child_by_field_name("consequence")
    if header is None or statement is None:
        return None
    condition = _first_child(header)
    if condition is None:
        return None
    preceding = []
    if statement.type == "statement_block":
        statements = [child for child in statement.named_children if not child.is_extra]
        if not statements:
            return None
        *preceding, statement = statements
    if statement.type == "continue_statement" and not preceding and statement.child_by_field_name("label") is None:
        return condition, "false"  # `if (!ok) continue;` skips the item: a reject guard, like `return false`
    value = _first_child(statement)
    if value is None:
        return None
    value = _unwrap(value)
    if preceding:
        if statement.type != "return_statement" or value.type not in {"false", "null"}:
            return None
        if not all(child.type == "expression_statement" and _first_child(child).type == "call_expression" for child in preceding):
            return None
        return condition, (value.type, *(syntax_tokens(child, source) for child in preceding))
    if statement.type == "return_statement" and value.type in {"false", "null", "true"}:
        return condition, value.type
    if statement.type == "throw_statement":
        return condition, syntax_tokens(value, source)
    return None


def _returns_true_next(condition: Node) -> bool:
    statement = condition.parent.parent.next_named_sibling  # condition -> (header) -> if_statement
    while statement is not None and statement.is_extra:
        statement = statement.next_named_sibling
    value = _first_child(statement) if statement is not None and statement.type == "return_statement" else None
    return value is not None and _unwrap(value).type == "true"


def _refusal(node: Node, source: bytes) -> Exit | None:
    if node.type != "if_statement" or node.has_error or node.child_by_field_name("alternative") is not None:
        return None
    if node.parent is None or node.parent.type not in {"statement_block", "switch_case"}:
        return None
    header, statement = node.child_by_field_name("condition"), node.child_by_field_name("consequence")
    condition = _first_child(header) if header is not None else None
    if condition is None or statement is None:
        return None
    preceding = []
    if statement.type == "statement_block":
        statements = [child for child in statement.named_children if not child.is_extra]
        if not statements:
            return None
        *preceding, statement = statements
        if not all(child.type == "expression_statement" and _first_child(child).type == "call_expression" for child in preceding):
            return None
    if statement.type == "throw_statement":
        return Exit(condition, True, syntax_tokens(statement, source))
    if statement.type != "return_statement":
        return None
    value = _first_child(statement)
    if value is None:
        # a call before a bare return is the work itself, not a refusal
        return None if preceding else Exit(condition, False, ())
    value = _unwrap(value)
    if _is_condition_operator(value) or not is_answer(value, source, _ANSWERS, _CALLS, {"true"}):
        return None
    return Exit(condition, False, syntax_tokens(value, source))


def _succeeds(statement: Node | None, exits: list[Exit], source: bytes) -> bool:
    if statement is None:
        return all(found.raises for found in exits)
    if statement.type in {"expression_statement", "lexical_declaration", "variable_declaration"}:
        return True
    if statement.type != "return_statement" or (value := _first_child(statement)) is None:
        return False
    value = _unwrap(value)
    if value.type not in _ANSWERS | {"true"}:
        return False
    return syntax_tokens(value, source) not in {found.answer for found in exits if not found.raises}


def _is_condition_operator(node: Node) -> bool:
    return node.type == "binary_expression" and _is_condition(node)


def _switch_context(node: Node, scope: Node, source: bytes) -> tuple[Node, Node] | Literal[False] | None:
    parent = node.parent
    context = None
    while parent is not None and parent != scope:
        if parent.type in {"switch_case", "switch_default"}:
            if context is not None or parent.type == "switch_default":
                return False
            value = parent.child_by_field_name("value")
            statement = parent.parent.parent
            selector = statement.child_by_field_name("value")
            if selector is None or selector.has_error or value is None or not _has_distinct_switch_entry(parent, value, source):
                return False
            context = selector, value
        parent = parent.parent
    return context


def _last_statement(node: Node) -> Node | None:
    return next((child for child in reversed(node.named_children) if not child.is_extra), None)


def _has_distinct_switch_entry(case: Node, value: Node, source: bytes) -> bool:
    def case_literal(value: Node | None) -> tuple | None:
        if value is None:
            return None
        value = _unwrap(value)
        if value.type == "number":
            return _number_literal(_text(value, source))
        if value.type == "string" and (literal := _static_string(value, source)) is not None:
            return ("lit", "str", literal)
        return None

    current = case_literal(value)
    if current is None:
        return False
    previous = case.prev_named_sibling
    while previous is not None and previous.is_extra:
        previous = previous.prev_named_sibling
    if previous is not None:
        if previous.has_error:
            return False
        last = _last_statement(previous)
        while last is not None and last.type == "statement_block":
            last = _last_statement(last)
        if last is None or last.type not in {"break_statement", "return_statement", "throw_statement", "continue_statement"}:
            return False
    while previous is not None:
        if previous.type == "switch_case":
            earlier = case_literal(previous.child_by_field_name("value"))
            if earlier is None or earlier == current:
                return False
        previous = previous.prev_named_sibling
    return True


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


def _class_prefix(scope: Node, source: bytes) -> str:
    """`Portal.` for a class method, so same-named methods of different classes are different homes."""
    body = scope.parent
    if scope.type == "method_definition" and body is not None and body.type == "class_body":
        name = body.parent.child_by_field_name("name") if body.parent is not None else None
        if name is not None:
            return _text(name, source) + "."
    return ""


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
    expression: Node, source: bytes, cached_names: dict[Node, set[str]],
) -> tuple[dict[str, Node], dict[str, str]]:
    names: dict[str, Node] = {}
    properties = {}
    function_depth = 0
    child, parent = expression, expression.parent
    while parent is not None:
        if parent.type in _FUNCTIONS:
            parameters = parent.child_by_field_name("parameters") or parent.child_by_field_name("parameter")
            body = parent.child_by_field_name("body")
            if parent not in cached_names:
                local = set(_bound_names(parameters, source))
                if body is not None and body.type == "statement_block":
                    for node in walk(body, stop_at=_FUNCTIONS | {"class_static_block"}):
                        if node.type == "variable_declaration":
                            local.update(_declaration_names(node, source))
                        elif node.type == "for_in_statement":
                            kind = node.child_by_field_name("kind")
                            if kind is not None and kind.type == "var":
                                local.update(_bound_names(node.child_by_field_name("left"), source))
                cached_names[parent] = local
            prefix = f"outer[{function_depth}]." if function_depth else ""
            sources = _parameter_properties(parent, source)
            rebound = _rebound_parameters(body, expression, sources, source)
            properties.update({
                name: prefix + path
                for name, path in sources.items()
                if name not in names and name not in rebound
            })
            visible = cached_names[parent] if child == body else _bound_names(parameters, source)
            for name in visible:
                names.setdefault(name, rebound.get(name, parent))
            function_depth += 1
        elif parent.type == "statement_block":
            if parent not in cached_names:
                cached_names[parent] = {
                    name
                    for child in parent.named_children
                    if child.type == "lexical_declaration"
                    for name in _declaration_names(child, source)
                }
            for name in cached_names[parent]:
                names.setdefault(name, parent)
        elif parent.type == "for_in_statement":
            kind = parent.child_by_field_name("kind")
            if kind is not None and kind.type in {"let", "const"}:
                for name in _bound_names(parent.child_by_field_name("left"), source):
                    names.setdefault(name, parent)
        child, parent = parent, parent.parent
    return names, properties


def _rebound_parameters(
    body: Node | None, expression: Node, properties: dict[str, str], source: bytes,
) -> dict[str, Node]:
    if not properties or body is None or body.type != "statement_block":
        return {}
    rebound = {}
    for statement in body.named_children:
        if statement.end_byte > expression.start_byte:
            break
        if statement.type != "expression_statement":
            continue
        assignment = _first_child(statement)
        if assignment is None or assignment.type != "assignment_expression":
            continue
        left, right = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        if left is None or left.type != "identifier" or right is None:
            continue
        name = _text(left, source)
        if name in properties and not any(node.type == "identifier" and _text(node, source) == name for node in walk(right)):
            rebound[name] = assignment
    return rebound


def _declaration_names(declaration: Node, source: bytes) -> Iterator[str]:
    for child in declaration.named_children:
        if child.type == "variable_declarator":
            yield from _bound_names(child.child_by_field_name("name"), source)


def _bound_names(node: Node | None, source: bytes) -> Iterator[str]:
    if node is None:
        return
    if node.type in {"identifier", "shorthand_property_identifier_pattern"}:
        yield _text(node, source)
    elif node.type in _TYPED_PARAMETERS:
        yield from _bound_names(node.child_by_field_name("pattern"), source)
    elif node.type in {"assignment_pattern", "object_assignment_pattern"}:
        yield from _bound_names(node.child_by_field_name("left"), source)
    elif node.type == "pair_pattern":
        yield from _bound_names(node.child_by_field_name("value"), source)
    elif node.type in _PATTERNS:
        for child in node.named_children:
            yield from _bound_names(child, source)


def _parameter_properties(scope: Node, source: bytes) -> dict[str, str]:
    properties = {}
    parameters = scope.child_by_field_name("parameters")
    if parameters is None:
        return properties
    for index, parameter in enumerate(child for child in parameters.named_children if not child.is_extra):
        path = f"parameter[{index}]"
        if parameter.type == "assignment_pattern" or parameter.type in _TYPED_PARAMETERS:
            typed = parameter.type in _TYPED_PARAMETERS
            default = parameter.child_by_field_name("value" if typed else "right")
            if default is not None:
                path += f"={syntax_tokens(default, source)!r}"
            parameter = parameter.child_by_field_name("pattern" if typed else "left")
        if parameter is not None:
            properties.update(_object_properties(parameter, path, source))
    return properties


def _object_properties(node: Node, path: str, source: bytes) -> Iterator[tuple[str, str]]:
    if node.type != "object_pattern":
        return
    for binding in node.named_children:
        if binding.type == "shorthand_property_identifier_pattern":
            key = _text(binding, source)
            yield key, f"{path}.{key}"
        elif binding.type == "object_assignment_pattern":
            left, right = binding.child_by_field_name("left"), binding.child_by_field_name("right")
            if left is not None and right is not None:
                key = _text(left, source)
                yield key, f"{path}.{key}={syntax_tokens(right, source)!r}"
        elif binding.type == "pair_pattern":
            key = binding.child_by_field_name("key")
            value = binding.child_by_field_name("value")
            if key is None or value is None:
                continue
            name = _static_string(key, source)
            name = name if name is not None else _text(key, source)
            segment = f".{name}" if name.isidentifier() else f"[{name!r}]"
            next_path = path + segment
            if value.type == "assignment_pattern":
                default = value.child_by_field_name("right")
                if default is not None:
                    next_path += f"={syntax_tokens(default, source)!r}"
                value = value.child_by_field_name("left")
                if value is None:
                    continue
            if value.type == "identifier":
                yield _text(value, source), next_path
            else:
                yield from _object_properties(value, next_path, source)


def _condition_tree(
    node: Node, source: bytes, local_names: dict[str, Node], bindings: dict[tuple[str, Node | None], str],
    properties: dict[str, str], module: _Module, folded: frozenset[str] = frozenset(),
) -> tuple | str:
    def term(child: Node, folded: frozenset[str] = folded) -> tuple | str:
        return _condition_tree(child, source, local_names, bindings, properties, module, folded)

    def placeholder(name: str, scope: Node | None) -> str:
        return bindings.setdefault((name, scope), f"${len(bindings)}")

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
        if name in local_names and name not in folded:
            # `const ok = a && b; if (!ok)` and `const { a } = o` compare as the expressions they stand for.
            const = _const_value(name, local_names[name], node, source)
            if const is not None:
                value, keys = const
                tree = term(value, folded | {name})
                for key in keys:
                    tree = ("attr", tree, key)
                return tree
        if name in local_names:
            if name not in properties:
                return placeholder(name, local_names[name])
            if (path := _PLAIN_PATH.fullmatch(properties[name])) is None:
                return ("destructured", properties[name], placeholder(name, local_names[name]))
            tree = placeholder("{" + path[1], local_names[name])
            for key in path[2].split(".")[1:]:
                tree = ("attr", tree, key)
            return tree
        return module.constants.get(name) or ("global", name)
    if node.type == "this":
        return placeholder("this", None)
    if node.type == "binary_expression":
        operator = node.child_by_field_name("operator").type
        left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
        if operator in _LOGICAL:
            return (_LOGICAL[operator], *(term(child) for child in boolean_operands(node, operator)))
        if operator in {"==", "!=", "===", "!=="}:
            null_on_left = _unwrap(left).type == "null"
            if null_on_left or _unwrap(right).type == "null":
                if null_on_left:
                    left, right = right, left
                test = ("null_test", "strict" if len(operator) == 3 else "nullish", term(left))
                return ("not", test) if operator.startswith("!") else test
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
        arguments = node.child_by_field_name("arguments")
        if _text(callee, source) == "Boolean" and "Boolean" not in local_names.keys() | module.names:
            values = [child for child in arguments.named_children if not child.is_extra]
            if len(values) == 1 and values[0].type != "spread_element":
                return term(values[0])
        function = _text(callee, source) if callee.type == "identifier" else chain_base(callee)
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


def _const_value(name: str, scope: Node, use: Node, source: bytes) -> tuple[Node, tuple[str, ...]] | None:
    """The expression a `const` declared earlier in `scope` binds to `name`, with property keys for destructuring."""
    if scope.type != "statement_block":
        return None
    for statement in scope.named_children:
        if statement.start_byte >= use.start_byte:
            return None
        if statement.type != "lexical_declaration" or _text(statement, source).split(None, 1)[0] != "const":
            continue
        for declarator in statement.named_children:
            if declarator.type != "variable_declarator":
                continue
            target, value = declarator.child_by_field_name("name"), declarator.child_by_field_name("value")
            if target is None or value is None:
                continue
            if target.type == "identifier" and _text(target, source) == name:
                return None if _holds_state(value) else (value, ())
            if target.type == "object_pattern":
                for bound, path in _object_properties(target, "", source):
                    if bound == name and "=" not in path and "[" not in path:
                        return value, tuple(path.split(".")[1:])
    return None


def _holds_state(value: Node) -> bool:
    inner = _unwrap(value)
    if inner.type == "new_expression":
        inner = inner.child_by_field_name("arguments")
        if inner is None:
            return True
    elif inner.type not in {"array", "object"}:
        return False
    leaves = [node.type for node in walk(inner) if node.is_named and not node.named_child_count]
    literals = {"false", "null", "number", "string_fragment", "true"}
    # a container of literals is a constant, anything else is filled or read as an object later
    return not literals.intersection(leaves) or not set(leaves) <= literals | {"property_identifier"}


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
