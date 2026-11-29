from ast import literal_eval
from collections.abc import Callable, Iterator, Sequence
from math import isfinite
from typing import Literal

from tree_sitter import Node, Tree

from ..model import Fragment, Location
from ._syntax import Exit, boolean_operands, exit_chain, guard_group, if_context, is_answer, syntax_tokens, verdict
from ._syntax import CRITICAL, MAX_NEGATIONS, negation_run
from ._syntax import source_text as _text
from ._syntax import unwrap_parentheses as _unwrap
from ._syntax import walk as _walk
from ._values import Values

_CONDITIONS = {
    "attribute", "boolean_operator", "call", "comparison_operator", "identifier", "not_operator",
}
_LITERALS = {"false", "float", "integer", "none", "string", "true"}
_COMPARISON_OPERATORS = {"==", "!=", "<", "<=", ">", ">="}
# `while` and `assert` are left out on purpose: on real code they hold loop bounds and invariants
# (`i < len(xs)`, `self.con is not None`), which repeat without being copies of a rule.
_SITES = frozenset({"elif_clause", "if_clause", "if_statement", "lambda", "return_statement"})
_SENTINELS = frozenset({"NotImplemented", "Ellipsis"})
# Builtins and string methods whose result is a value, never a yes/no answer.
_VALUE_CALLS = frozenset({
    "str", "repr", "int", "float", "list", "dict", "tuple", "set", "frozenset", "sorted", "reversed",
    "sum", "min", "max", "len", "abs", "round", "format", "join", "replace", "strip", "lstrip",
    "rstrip", "lower", "upper", "split", "rsplit", "encode", "decode", "copy",
})
_FOLDABLE = _CONDITIONS | _LITERALS | {"subscript", "unary_operator"}
_QUANTIFIERS = {"all": "and", "any": "or"}
_ANSWERS = {"call", "dictionary", "false", "float", "integer", "list", "none", "string", "tuple"}
_VERDICTS = {"boolean_operator", "comparison_operator", "not_operator", "true"}
_SCOPES = frozenset({
    "class_definition", "dictionary_comprehension", "function_definition",
    "generator_expression", "lambda", "list_comprehension", "set_comprehension",
})
_TARGET_PATTERNS = {
    "as_pattern_target", "dictionary_splat_pattern", "list_pattern", "list_splat_pattern", "pattern_list", "tuple_pattern",
}


type _Form = Literal["accept", "reject"]
type _Predicate = tuple[Sequence[Node], _Form, str]
type _Note = Callable[[Node, str], None]


def extract(file: str, tree: Tree, source: bytes, notes: list[str] | None = None) -> list[Fragment]:
    """Collect predicate sites in source order, retaining branch context and patch spans."""
    fragments: list[Fragment] = []
    locals_by_scope: dict[Node, set[str]] = {}
    grouped_guards: set[Node] = set()
    chained: set[Node] = set()
    values = Values(tree.root_node, source)

    def note(node: Node, reason: str) -> None:
        if notes is not None:
            notes.append(f"{file}:{node.start_point.row + 1}: {reason}")

    for node in _walk(tree.root_node):
        if node.type in {"match_statement", "while_statement"}:
            note(node, f"{node.type.split('_')[0]} control flow")
        if node.type not in _SITES:
            continue
        if node in grouped_guards or node.has_error:
            continue
        scope = node if node.type == "lambda" else _enclosing_function(node)
        if scope is None:
            continue
        symbol = (_lambda_symbol(scope, source) if scope.type == "lambda"
                  else _class_prefix(scope, source) + _text(scope.child_by_field_name("name"), source))
        context = [] if node == scope else if_context(node, scope)
        if context is None:
            continue
        local_names = _local_names(scope, source, locals_by_scope)
        values.inlined.clear()
        if node.type in {"if_statement", "elif_clause"}:
            predicates = _branch_predicates(node, source, grouped_guards, chained, values.inlined, note)
        elif node.type == "if_clause":
            clauses = node.parent.named_children
            loops = [c for c in clauses if c.type == "for_in_clause"]
            filters = [c for c in clauses if c.type == "if_clause"]
            if node != filters[-1]:
                continue
            if node.parent.has_error:
                note(node, "incomplete comprehension")
                continue
            if len(loops) != 1:
                note(node, "nested comprehension")
                continue
            targets = set(_bound_names(loops[0].child_by_field_name("left"), source))
            if any(_text(n, source) in targets for outer, _ in context
                   for n in _walk(outer) if n.type == "identifier"):
                note(node, "comprehension target shadows a branch variable")
                continue
            local_names = local_names | targets
            context = [*context, *((_return_value(c), True) for c in filters[:-1])]
            predicates = [([_return_value(node)], "accept", "filter")]
        else:
            predicates = _value_predicates(node, source, local_names, values, note)
            if predicates and node.type == "return_statement":
                # Contiguous terminating guards establish a straight-line path to this return.
                preceding = []
                sibling = node.prev_named_sibling
                while sibling is not None:
                    if not sibling.is_extra:
                        guard = _guard(sibling, source)
                        chain = _elif_chain(sibling, source) if guard is None else None
                        if guard is None and chain is None:
                            break
                        tests = [guard[0]] if guard is not None else chain[0]
                        preceding.extend((test, False) for test in reversed(tests))
                    sibling = sibling.prev_named_sibling
                context = [*context, *reversed(preceding)]
                if context and not _returns_boolean(scope):
                    # a printer or builder returning a value under an if answers "what", not "yes or no"
                    predicates = [p for p in predicates if p[2] or _returns_match(p[0][0], source)]
        for expressions, form, decision in predicates:
            negated = _unwrap(expressions[0]) if len(expressions) == 1 else None
            if (node.type == "if_statement" and negated is not None and negated.type == "not_operator"
                    and decision not in {"else action", "conditional choice"}):
                # `ok = a and b` then `if not ok: return`: the guard rejects exactly when `a and b` fails.
                name = negated.child_by_field_name("argument")
                definition = _adjacent_definition(node, name, source) if name is not None and name.type == "identifier" else None
                if definition is not None and _accept_condition(definition):
                    expressions, form = [definition], ("accept" if form == "reject" else "reject")
            if node.type == "if_statement" and len(expressions) == 1 and expressions[0].type == "identifier":
                definition = _adjacent_definition(node, expressions[0], source)
                if definition is not None and _accept_condition(definition):
                    expressions = [definition]
                elif _text(expressions[0], source) in local_names and values.local(expressions[0]) is None:
                    note(node, "branch variable treated symbolically")
            line = node.start_point.row + 1
            run = negation_run([*expressions, *(outer for outer, _ in context)], _negated)
            if run > MAX_NEGATIONS:
                if notes is not None:
                    notes.append(f"{CRITICAL}{file}:{line}: {run} negations in a row (limit {MAX_NEGATIONS}), "
                                 "condition not analysed")
                continue
            try:
                fragments.append(_fragment(file, source, symbol, local_names, values, context, expressions,
                                           form, decision, line))
            except RecursionError:
                if notes is not None:
                    notes.append(f"{CRITICAL}{file}:{line}: condition nested too deeply, not analysed")
    return fragments


def _branch_predicates(
    node: Node, source: bytes, grouped_guards: set[Node], chained: set[Node], inlined: dict[Node, Node], note: _Note,
) -> list[_Predicate]:
    chain = exit_chain(node, source, chained, _refusal, _guard, _succeeds, _defines, inlined)
    whole = [] if chain is None else [(chain, "reject", "")]
    return [*whole, *_own_predicates(node, source, grouped_guards, inlined, note)]


def _own_predicates(
    node: Node, source: bytes, grouped_guards: set[Node], inlined: dict[Node, Node], note: _Note,
) -> list[_Predicate]:
    chain = _elif_group(node, source, grouped_guards)
    group = ([chain[0]], chain[1]) if chain else guard_group(node, source, grouped_guards, _guard, _defines, inlined)
    if group is not None:
        runs, outcome = group
        return [(expressions, "accept" if outcome == "true" else "reject", "") for expressions in runs]

    condition = node.child_by_field_name("condition")
    statements = _statements(node.child_by_field_name("consequence"))
    if statements and all(s.type == "expression_statement" for s in statements[:-1]):
        last = statements[-1]
        if last.type == "raise_statement":
            return [([condition], "reject", "")]
        if last.type == "return_statement":
            value = _return_value(last)
            if value is None or _unwrap(value).type in {"false", "none"}:
                return [([condition], "reject", "")]
            if _unwrap(value).type == "true":
                return [([condition], "accept", "")]
            if (form := verdict(_unwrap(value), source)) is not None:
                return [([condition], form, "")]
    for statement in statements:
        if statement.type == "expression_statement":
            expr = _return_value(statement)
            decision = "branch"
            if expr is not None and expr.type == "call":
                callee = expr.child_by_field_name("function")
                member = callee.child_by_field_name("attribute")
                decision = "call " + _text(member or callee, source)
            return [([condition], "accept", decision)]
        if statement.type == "continue_statement" and statement is statements[-1]:
            # `if not ok: continue` skips the item: a reject guard of the rule the loop applies
            note(node, "only the current iteration is modeled")
            return [([condition], "reject", "")]
        if statement.type in {"break_statement", "continue_statement"}:
            note(node, "only the current iteration is modeled")
            return [([condition], "accept", statement.type.removesuffix("_statement"))]
        if statement.type in {"raise_statement", "return_statement"}:
            value = _return_value(statement)
            if value and _unwrap(value).type in _LITERALS:
                return [([condition], "accept", "return " + _text(value, source))]
            if value and _unwrap(value).type in {"list", "tuple", "set", "dictionary"}:
                # A returned constant container is also an observable branch outcome.
                if not any(n.type in _CONDITIONS for n in _walk(value)):
                    return [([condition], "accept", "return " + _unwrap(value).type)]
            break
    # Nested guards and returned expressions carry the enclosing condition themselves.
    if statements and all(s.type == "pass_statement" for s in statements):
        alternatives = node.children_by_field_name("alternative")
        if len(alternatives) == 1 and alternatives[0].type == "else_clause":
            body = alternatives[0].child_by_field_name("body")
            if any(s.type == "expression_statement" for s in _statements(body)):
                return [([condition], "reject", "else action")]
    if statements and any(s.type not in {"if_statement", "pass_statement", "return_statement"} for s in statements):
        note(node, "unmodeled branch outcome")
    return []


def _elif_group(node: Node, source: bytes, grouped_guards: set[Node]) -> tuple[list[Node], str | tuple] | None:
    chain = _elif_chain(node, source)
    if chain is None:
        return None
    expressions, outcome = chain
    grouped_guards.update(node.children_by_field_name("alternative"))
    sibling = node.next_named_sibling
    while sibling is not None:
        if not sibling.is_extra:
            guard = _guard(sibling, source)
            if guard is None or guard[1] != outcome:
                break
            expressions = [*expressions, guard[0]]
            grouped_guards.add(sibling)
        sibling = sibling.next_named_sibling
    return expressions, outcome


def _value_predicates(
    node: Node, source: bytes, local_names: set[str], values: Values, note: _Note,
) -> list[_Predicate]:
    value = node.child_by_field_name("body") if node.type == "lambda" else _return_value(node)
    if value is None:
        return []
    inner = _unwrap(value)
    if inner.type == "identifier" and _text(inner, source) in _SENTINELS and _text(inner, source) not in local_names:
        return []  # `return NotImplemented` hands the operation back, it tests nothing
    if inner.type == "identifier" and node.type == "return_statement":
        assigned = _adjacent_definition(node, inner, source)
        if assigned is not None:
            value, inner = assigned, _unwrap(assigned)
        elif _text(inner, source) in local_names:
            resolved = values.local(inner)
            if resolved is not None:
                value, inner = resolved, _unwrap(resolved)
            else:
                # `return node`: what the local holds is unknown, only the enclosing ifs would compare
                note(node, "unresolved return value")
                return []
    if node.type == "return_statement" and _returns_value(inner, source, local_names):
        return []
    if inner.type == "dictionary":
        predicates = []
        for pair in inner.named_children:
            field = pair.child_by_field_name("value")
            if field is None:
                continue
            key = _text(pair.child_by_field_name("key"), source)
            if _unwrap(field).type == "identifier" and node.type == "return_statement":
                assigned = _adjacent_definition(node, _unwrap(field), source)
                if assigned is not None:
                    field = assigned
            if _unwrap(field).type in {"comparison_operator", "boolean_operator", "not_operator"}:
                predicates.append(([field], "accept", "field " + key))
            elif _unwrap(field).type in {"identifier", "call"}:
                note(field, f"unresolved value of field {key}")
        return predicates
    if inner.type == "conditional_expression":
        yes, test, no = _statements(inner)
        if yes.type == no.type and yes.type in {"false", "true", "none"}:
            return []
        form = "reject" if yes.type == "false" and no.type == "true" else "accept"
        return [([test], form, "conditional choice")]
    expressions = _accept_condition(value)
    if inner.type == "call":
        note(node, "call result treated symbolically")
    return [(expressions, "accept", "")] if expressions else []


def _returns_value(inner: Node, source: bytes, local_names: set[str]) -> bool:
    """A returned expression that gives a value, not a decision.

    `return sep.join(parts)`, `return list(x)`; `return cls or ''` (a value with a fallback);
    `return ERR` (a module constant written in capitals).
    """
    if inner.type == "call":
        return _callee_name(inner, source) in _VALUE_CALLS
    if inner.type == "boolean_operator" and inner.child_by_field_name("operator").type == "or":
        fallback = _unwrap(inner.child_by_field_name("right"))
        return fallback.type in {"string", "integer", "float", "list", "dictionary", "tuple"}
    if inner.type == "identifier":
        name = _text(inner, source)
        return name not in local_names and name.isupper() and len(name) > 1
    return False


def _callee_name(call: Node, source: bytes) -> str:
    callee = call.child_by_field_name("function")
    if callee is not None and callee.type == "attribute":
        callee = callee.child_by_field_name("attribute")
    return _text(callee, source)


def _returns_match(expression: Node, source: bytes) -> bool:
    """A pattern match expresses success or failure even when returned as a match object."""
    call = _unwrap(expression)
    if call.type != "call":
        return False
    callee = call.child_by_field_name("function")
    return callee is not None and callee.type == "attribute" and _callee_name(call, source) in {"match", "fullmatch"}


def _negated(node: Node) -> Node | None:
    return node.child_by_field_name("argument") if node.type == "not_operator" else None


_BOOLEAN_VALUES = {"true", "false", "comparison_operator", "boolean_operator", "not_operator"}


def _returns_boolean(scope: Node) -> bool:
    """Some return of this function (not of a nested one) is a yes/no value."""
    stack = list(scope.named_children)
    while stack:
        node = stack.pop()
        if node.type in {"function_definition", "lambda", "class_definition"}:
            continue
        if node.type == "return_statement":
            value = _return_value(node)
            if value is not None and _unwrap(value).type in _BOOLEAN_VALUES:
                return True
        stack.extend(node.named_children)
    return False


def _statements(body: Node | None) -> list[Node]:
    return [] if body is None else [child for child in body.named_children if not child.is_extra]


def _adjacent_definition(statement: Node, name: Node, source: bytes) -> Node | None:
    previous = statement.prev_named_sibling
    while previous is not None and previous.is_extra:
        previous = previous.prev_named_sibling
    if previous is not None and previous.type == "expression_statement":
        assignment = _return_value(previous)
        if assignment is not None and assignment.type == "assignment":
            if _text(assignment.child_by_field_name("left"), source) == _text(name, source):
                return assignment.child_by_field_name("right")
    return None


def _fragment(
    file: str, source: bytes, symbol: str, local_names: set[str], values: Values,
    context: list[tuple[Node, bool]], expressions: Sequence[Node], form: _Form, decision: str, use_line: int,
) -> Fragment:
    bindings: dict[str, str] = {}
    outer = []
    for predicate, positive in context:
        term = _condition_tree(predicate, source, local_names, bindings, values)
        outer.append(term if positive else ("not", term))
    terms = [_condition_tree(expr, source, local_names, bindings, values) for expr in expressions]
    condition = terms[0] if len(terms) == 1 else ("or", *terms)
    if outer:
        if form == "reject" and decision in {"else action", "conditional choice"}:
            # The editable leaf has negative polarity, but the path is still required.
            condition = ("not", ("and", *outer, ("not", condition)))
        else:
            condition = ("and", *outer, condition)
    if isinstance(condition, str):
        condition = ("name", condition)
    first, last = expressions[0], expressions[-1]
    start = context[0][0] if context else first
    return Fragment(
        language="python", loc=Location(file, start.start_point.row + 1, max(use_line, last.end_point.row + 1)),
        span=(last.start_byte, last.end_byte), symbol=symbol, form=form, tree=condition,
        bindings=tuple((placeholder, name) for name, placeholder in bindings.items()),
        text=" or ".join(_text(expression, source) for expression in expressions), decision=decision,
    )


def _return_value(node: Node) -> Node | None:
    return next((child for child in node.named_children if not child.is_extra), None)


def _accept_condition(expression: Node | None) -> tuple[Node, ...]:
    if expression is None or expression.has_error or _unwrap(expression).type not in _CONDITIONS:
        return ()
    return (expression,)


def _defines(statement: Node, source: bytes) -> tuple[tuple[str, ...], Node] | None:
    assignment = _return_value(statement) if statement.type == "expression_statement" else None
    if assignment is None or assignment.type != "assignment" or assignment.has_error:
        return None
    name, value = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
    if name is None or value is None or name.type != "identifier" or value.type == "assignment":
        return None
    return (_text(name, source),), value


def _guard(node: Node, source: bytes) -> tuple[Node, str | tuple] | None:
    if node.type != "if_statement" or node.has_error or node.child_by_field_name("alternative") is not None:
        return None
    return _guard_clause(node, source)


def _elif_chain(node: Node, source: bytes) -> tuple[list[Node], str | tuple] | None:
    if node.type != "if_statement" or node.has_error:
        return None
    alternatives = node.children_by_field_name("alternative")
    if not alternatives or any(alternative.type != "elif_clause" for alternative in alternatives):
        return None
    guards = [_guard_clause(clause, source) for clause in (node, *alternatives)]
    if any(guard is None for guard in guards) or len({guard[1] for guard in guards}) != 1:
        return None
    return [guard[0] for guard in guards], guards[0][1]


def _guard_clause(node: Node, source: bytes) -> tuple[Node, str | tuple] | None:
    condition = node.child_by_field_name("condition")
    body = node.child_by_field_name("consequence")
    if condition is None or body is None:
        return None
    statements = [child for child in body.named_children if not child.is_extra]
    if not statements:
        return None
    *prefix, statement = statements
    if any(s.type != "expression_statement" or _return_value(s).type != "call" for s in prefix):
        return None
    if statement.type == "raise_statement":
        return condition, syntax_tokens(body if prefix else statement, source)
    if statement.type == "return_statement":
        value = _return_value(statement)
        outcome = _unwrap(value).type if value is not None else "none"
        if outcome in {"false", "none", "true"}:
            if prefix and outcome != "true":
                return condition, (outcome, syntax_tokens(body, source))
            return condition, outcome
    return None


def _refusal(node: Node, source: bytes) -> Exit | None:
    if node.type != "if_statement" or node.has_error or node.child_by_field_name("alternative") is not None:
        return None
    condition = node.child_by_field_name("condition")
    statements = _statements(node.child_by_field_name("consequence"))
    if condition is None or not statements:
        return None
    *prefix, statement = statements
    if any(s.type != "expression_statement" or _return_value(s).type != "call" for s in prefix):
        return None
    if statement.type == "raise_statement":
        return Exit(condition, True, syntax_tokens(statement, source))
    if statement.type != "return_statement":
        return None
    value = _return_value(statement)
    if value is None:
        # a call before a bare return is the work itself, not a refusal
        return None if prefix else Exit(condition, False, ())
    value = _unwrap(value)
    if not is_answer(value, source, _ANSWERS, {"call"}, _VERDICTS):
        return None
    return Exit(condition, False, syntax_tokens(value, source))


def _succeeds(statement: Node | None, exits: list[Exit], source: bytes) -> bool:
    if statement is None:
        return all(found.raises for found in exits)
    if statement.type == "expression_statement":
        return True
    if statement.type != "return_statement" or (value := _return_value(statement)) is None:
        return False
    value = _unwrap(value)
    if value.type not in _ANSWERS | {"true"}:
        return False
    return syntax_tokens(value, source) not in {found.answer for found in exits if not found.raises}


def _enclosing_function(node: Node) -> Node | None:
    parent = node.parent
    while parent is not None:
        if parent.type in {"function_definition", "lambda"}:
            return parent
        if parent.type == "class_definition":
            break
        parent = parent.parent
    return None


def _class_prefix(function: Node, source: bytes) -> str:
    """`Portal.` for a method, so same-named methods of different classes are different homes."""
    parent = function.parent
    while parent is not None and parent.type in {"block", "decorated_definition"}:
        if parent.type == "block" and parent.parent is not None and parent.parent.type == "class_definition":
            return _text(parent.parent.child_by_field_name("name"), source) + "."
        parent = parent.parent
    return ""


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
    node: Node, source: bytes, local_names: set[str], bindings: dict[str, str], values: Values,
) -> tuple | str:
    def term(child: Node) -> tuple | str:
        return _condition_tree(child, source, local_names, bindings, values)

    def base(child: Node) -> tuple | str:
        # an object being read from stays a name, only values are substituted
        inner = _unwrap(child)
        if inner.type == "identifier" and inner not in values.inlined and (name := _text(inner, source)) in local_names:
            return bindings.setdefault(name, f"${len(bindings)}")
        return term(child)

    node = _unwrap(node)
    if (assigned := values.inlined.get(node)) is not None:
        return term(assigned)
    if node.type == "identifier":
        name = _text(node, source)
        if name in local_names:
            value = values.local(node)
            if value is not None and _unwrap(value).type in _FOLDABLE:
                return term(value)
            return bindings.setdefault(name, f"${len(bindings)}")
        constant = values.constant(name)
        return _literal(constant, source) if constant is not None else ("global", name)
    if node.type == "attribute":
        return ("attr", base(node.child_by_field_name("object")), _text(node.child_by_field_name("attribute"), source))
    if node.type == "subscript":
        indexes = node.children_by_field_name("subscript")
        key = _string_value(indexes[0], source) if len(indexes) == 1 and indexes[0].type == "string" else None
        if key is not None:
            return ("attr", base(node.child_by_field_name("value")), key)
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
        arguments = node.child_by_field_name("arguments")
        argument = _only_argument(arguments)
        if argument is not None and callee.type == "identifier" and _text(callee, source) not in local_names:
            builtin = _text(callee, source)
            if builtin == "bool":
                return term(argument)
            if builtin in _QUANTIFIERS and argument.type in {"list", "tuple"}:
                items = [child for child in argument.named_children if not child.is_extra]
                if items and all(item.type != "list_splat" for item in items):
                    terms = [term(item) for item in items]
                    return terms[0] if len(terms) == 1 else (_QUANTIFIERS[builtin], *terms)
        if (read := _getattr(callee, arguments, source, local_names)) is not None:
            return ("attr", base(read[0]), read[1])
        if argument is not None and argument.type == "string" and callee.type == "attribute":
            key = _string_value(argument, source)
            if key is not None and _text(callee.child_by_field_name("attribute"), source) == "get":
                return ("attr", base(callee.child_by_field_name("object")), key)
        function = _text(callee, source) if callee.type == "identifier" else term(callee)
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


def _only_argument(arguments: Node) -> Node | None:
    if arguments.type != "argument_list":
        return None
    children = [child for child in arguments.named_children if not child.is_extra]
    return children[0] if len(children) == 1 else None


def _getattr(callee: Node, arguments: Node, source: bytes, local_names: set[str]) -> tuple[Node, str] | None:
    name = _text(callee, source)
    if name != "getattr" or name in local_names or arguments.type != "argument_list":
        return None
    values = [child for child in arguments.named_children if not child.is_extra]
    if len(values) != 2 or values[1].type != "string":
        return None
    field = _string_value(values[1], source)
    return (values[0], field) if field is not None and field.isidentifier() else None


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
