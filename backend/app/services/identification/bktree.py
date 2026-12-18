"""BK-tree data structure for efficient Hamming distance search."""

from __future__ import annotations


def _hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


class BKTreeNode:
    """BK-tree node for efficient Hamming distance search."""

    __slots__ = ("card_id", "children", "hash_val")

    def __init__(self, card_id: str, hash_val: int):
        self.card_id = card_id
        self.hash_val = hash_val
        self.children: dict[int, BKTreeNode] = {}


class BKTree:
    """BK-tree for O(log n) nearest-neighbor search on perceptual hashes."""

    def __init__(self):
        self.root: BKTreeNode | None = None
        self.size = 0

    def insert(self, card_id: str, hash_val: int):
        node = BKTreeNode(card_id, hash_val)
        if self.root is None:
            self.root = node
            self.size = 1
            return

        current = self.root
        while True:
            dist = _hamming(current.hash_val, hash_val)
            if dist in current.children:
                current = current.children[dist]
            else:
                current.children[dist] = node
                self.size += 1
                return

    def search(self, query: int, max_distance: int) -> list[tuple[str, int]]:
        """Find all entries within max_distance. Returns list of (card_id, distance)."""
        if self.root is None:
            return []

        results = []
        stack = [self.root]

        while stack:
            node = stack.pop()
            dist = _hamming(node.hash_val, query)
            if dist <= max_distance:
                results.append((node.card_id, dist))

            low = max(0, dist - max_distance)
            high = dist + max_distance
            for d, child in node.children.items():
                if low <= d <= high:
                    stack.append(child)

        results.sort(key=lambda x: x[1])
        return results
