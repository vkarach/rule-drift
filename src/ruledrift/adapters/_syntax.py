from collections.abc import Callable, Container, Iterator
from typing import Hashable, NamedTuple

from tree_sitter import Node


def walk(root: Node, *, stop_at: frozenset[str] = frozenset()) -> Iterator[Node]:
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type not in stop_at and not node.is_extra:
            yield node
            pending.extend(reversed(node.named_children))


MAX_NEGATIONS = 10
CRITICAL = "critical: "


# index of the wrapped expression among the named children
_WRAPPERS = {
    "parenthesized_expression": 0, "as_expression": 0, "satisfies_expression": 0,
    "type_assertion": -1,
}


def negation_run(nodes: list[Node], is_negation: Callable[[Node], Node | None]) -> int:
    longest = 0
    for root in nodes:
        for node in walk(root):
            if is_negation(node) is None:
                continue
            outer = node.parent
            while outer is not None and outer.type == "parenthesized_expression":
                outer = outer.parent
            if outer is not None and is_negation(outer) is not None:
                continue  # counted from the outermost negation of the run
            run, current = 0, node
            while current is not None and (operand := is_negation(current)) is not None:
                run += 1
                current = unwrap_parentheses(operand)
            longest = max(longest, run)
    return longest


def unwrap_parentheses(node: Node) -> Node:
    while node.type in _WRAPPERS:
        children = [child for child in node.named_children if not child.is_extra]
        inner = next(iter(children[_WRAPPERS[node.type]:]), None)
        if inner is None:
            break
        node = inner
    return node


def source_text(node: Node | None, source: bytes) -> str:
    if node is None:
        return ""
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


Defines = Callable[[Node, bytes], tuple[tuple[str, ...], Node] | None]


def past_definitions(statement: Node, source: bytes, defines: Defines) -> tuple[Node, dict[Node, Node]]:
    # values computed only for the next check do not end a run of guards
    pending: list[tuple[tuple[str, ...], Node]] = []
    current: Node | None = statement
    while current is not None:
        if not current.is_extra:
            if (found := defines(current, source)) is None:
                break
            pending.append(found)
        current = current.next_named_sibling
    if not pending or current is None or current.type != "if_statement":
        return statement, {}
    condition = current.child_by_field_name("condition")
    reads = [] if condition is None else [node for node in walk(condition) if _is_read(node)]
    uses: dict[Node, Node] = {}
    for names, value in pending:
        read = [node for node in reads if source_text(node, source) in names]
        if not read:
            return statement, {}
        uses.update(dict.fromkeys(read, value))
    return current, uses


def _is_read(node: Node) -> bool:
    parent = node.parent
    if node.type != "identifier" or parent is None:
        return False
    if parent.type == "attribute":
        return parent.child_by_field_name("attribute") != node
    return parent.type != "keyword_argument" or parent.child_by_field_name("name") != node


def guard_group(
    node: Node,
    source: bytes,
    grouped: set[Node],
    classify: Callable[[Node, bytes], tuple[Node, Hashable] | None],
    defines: Defines,
    inlined: dict[Node, Node],
) -> tuple[list[list[Node]], Hashable] | None:
    guard = classify(node, source)
    if guard is None:
        return None
    condition, outcome = guard
    expressions = [condition]
    adjacent: list[Node] | None = None  # the run before the first definition stays comparable on its own
    sibling = node.next_named_sibling
    while sibling is not None:
        if not sibling.is_extra:
            found, uses = past_definitions(sibling, source, defines)
            guard = classify(found, source)
            if guard is None or guard[1] != outcome:
                break
            expressions.append(guard[0])
            if found != sibling and adjacent is None:
                adjacent = expressions[:-1]
            if adjacent is None:
                grouped.add(found)
            inlined.update(uses)
            sibling = found
        sibling = sibling.next_named_sibling
    return [expressions] if adjacent is None else [adjacent, expressions], outcome


class Exit(NamedTuple):
    condition: Node
    raises: bool
    answer: tuple


def exit_chain(
    node: Node,
    source: bytes,
    chained: set[Node],
    refusal: Callable[[Node, bytes], Exit | None],
    classify: Callable[[Node, bytes], tuple[Node, Hashable] | None],
    succeeds: Callable[[Node | None, list[Exit], bytes], bool],
    defines: Defines,
    inlined: dict[Node, Node],
) -> list[Node] | None:
    if node in chained:
        return None
    run: list[tuple[Node, Exit]] = []
    across: dict[Node, Node] = {}
    sibling = node
    while sibling is not None:
        if not sibling.is_extra:
            target, uses = past_definitions(sibling, source, defines) if run else (sibling, {})
            found = refusal(target, source)
            if found is None:
                break
            run.append((target, found))
            across.update(uses)
            sibling = target
        sibling = sibling.next_named_sibling
    if len(run) < 2:
        return None
    outcomes = [classify(statement, source) for statement, _ in run]
    # equal answers are already one group
    if all(outcome is not None and outcome[1] == outcomes[0][1] for outcome in outcomes):
        return None
    if not succeeds(sibling, [found for _, found in run], source):
        return None
    chained.update(statement for statement, _ in run[1:])
    inlined.update(across)
    return [found.condition for _, found in run]


def is_answer(value: Node, source: bytes, kinds: Container[str], calls: Container[str], decides: Container[str]) -> bool:
    # a constant reply such as a message or error object, not work or a verdict
    if value.type not in kinds:
        return False
    for node in walk(value):
        if node.type in decides:
            return False
        if node.type in calls and (arguments := node.child_by_field_name("arguments")) is not None:
            if any(child.type in {"identifier", "attribute", "member_expression"} for child in walk(arguments)):
                return False
    return True


_VERDICT_KEYS = {"accepted", "allowed", "approved", "authorized", "eligible", "ok", "success", "valid"}


def verdict(value: Node, source: bytes) -> str | None:
    # a constant reply object such as {ok: false} says whether the request passed
    if value.type not in {"object", "dictionary"}:
        return None
    flags = set()
    for pair in value.named_children:
        key, flag = pair.child_by_field_name("key"), pair.child_by_field_name("value")
        if key is not None and flag is not None and source_text(key, source).strip("\"'") in _VERDICT_KEYS:
            flags.add(flag.type)
    return {frozenset({"false"}): "reject", frozenset({"true"}): "accept"}.get(frozenset(flags))


def boolean_operands(node: Node, operator: str) -> list[Node]:
    """Flatten long associative chains while preserving the existing short-tree shape."""
    left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
    pending = [right, left]
    operands = []
    while pending:
        current = pending.pop()
        inner = unwrap_parentheses(current)
        if inner.type == node.type and (token := inner.child_by_field_name("operator")) and token.type == operator:
            pending.extend((inner.child_by_field_name("right"), inner.child_by_field_name("left")))
        else:
            operands.append(current)
    return operands if len(operands) > 32 else [left, right]


def syntax_tokens(node: Node, source: bytes) -> tuple[tuple[str, str], ...]:
    """Compare exception expressions by tokens and ignore formatting and comments."""
    pending = [node]
    tokens = []
    while pending:
        child = pending.pop()
        if child.is_extra:
            continue
        if child.type in {"string", "template_string", "concatenated_string"} or not child.child_count:
            tokens.append((child.type, source_text(child, source)))
        else:
            pending.extend(reversed(child.children))
    return tuple(tokens)


def if_context(node: Node, scope: Node) -> list[tuple[Node, bool]] | None:
    """Return the enclosing if predicates in evaluation order."""
    conditions = []
    child, parent = node, node.parent
    while parent is not None and parent != scope:
        if parent.type in {"if_statement", "elif_clause"}:
            condition = parent.child_by_field_name("condition")
            if condition is None or condition.has_error:
                return None
            if child == parent.child_by_field_name("consequence"):
                conditions.append((condition, True))
            elif child.type in {"elif_clause", "else_clause"}:
                prior = []
                for alternative in parent.children_by_field_name("alternative"):
                    if alternative == child:
                        break
                    if alternative.type == "elif_clause":
                        test = alternative.child_by_field_name("condition")
                        if test is None or test.has_error:
                            return None
                        prior.append((test, False))
                conditions.extend(reversed(prior))
                conditions.append((condition, False))
            else:
                return None
        child, parent = parent, parent.parent
    conditions.reverse()
    return conditions
