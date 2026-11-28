from collections.abc import Iterator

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
