from collections.abc import Callable, Iterator

from tree_sitter import Node


def walk(root: Node, *, stop_at: frozenset[str] = frozenset()) -> Iterator[Node]:
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type not in stop_at and not node.is_extra:
            yield node
            pending.extend(reversed(node.named_children))


def unwrap_parentheses(node: Node) -> Node:
    while node.type == "parenthesized_expression":
        inner = next((child for child in node.named_children if not child.is_extra), None)
        if inner is None:
            break
        node = inner
    return node


def source_text(node: Node | None, source: bytes) -> str:
    if node is None:
        return ""
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def guard_group(
    node: Node,
    source: bytes,
    grouped: set[Node],
    classify: Callable[[Node, bytes], tuple[Node, str] | None],
) -> tuple[list[Node], str] | None:
    guard = classify(node, source)
    if guard is None:
        return None
    condition, outcome = guard
    expressions = [condition]
    sibling = node.next_named_sibling
    while sibling is not None:
        if not sibling.is_extra:
            guard = classify(sibling, source)
            if guard is None or guard[1] != outcome:
                break
            expressions.append(guard[0])
            grouped.add(sibling)
        sibling = sibling.next_named_sibling
    return expressions, outcome
