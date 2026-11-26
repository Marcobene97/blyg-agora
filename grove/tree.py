"""Theme tree: representation, validation, counts, serialization."""
from __future__ import annotations

from .model import Book, Doc, shelf_list

UNSORTED = "unsorted"


class TreeNode:
    def __init__(self, name: str, desc: str = ""):
        self.name = name
        self.desc = desc
        self.children: list["TreeNode"] = []

    def path(self, prefix: str = "") -> str:
        return f"{prefix}/{self.name}" if prefix else self.name

    def all_paths(self, prefix: str = "") -> list[str]:
        out = [self.path(prefix)]
        for c in self.children:
            out.extend(c.all_paths(self.path(prefix)))
        return out


class Tree:
    def __init__(self, root: TreeNode):
        self.root = root

    # ---- construction ----
    @classmethod
    def from_children_payload(cls, payload: dict) -> "Tree":
        """Build from LLM output {"children":[...]} (names validated)."""
        children = payload.get("children") or []
        if not children:
            raise ValueError("taxonomy payload has no children")
        root = TreeNode("root")
        for raw in children:
            node = _node_from_payload(raw, depth=1)
            if node:
                root.children.append(node)
        return cls(root)

    @classmethod
    def from_dict(cls, data: dict) -> "Tree":
        root = TreeNode(data.get("name", "root"), data.get("desc", ""))
        for raw in data.get("children", []):
            node = _node_from_payload(raw, depth=1)
            if node:
                root.children.append(node)
        return cls(root)

    def to_dict(self) -> dict:
        return _node_to_dict(self.root)

    # ---- access ----
    def all_paths(self) -> list[str]:
        out: list[str] = []
        for c in self.root.children:
            out.extend(c.all_paths())
        return out

    def find(self, path: str) -> TreeNode | None:
        parts = [p for p in path.split("/") if p]
        node = self.root
        for part in parts:
            nxt = next((c for c in node.children if c.name == part), None)
            if nxt is None:
                return None
            node = nxt
        return node

    def add_path(self, path: str, desc: str = "") -> bool:
        """Create missing intermediate nodes. Returns False if path invalid."""
        parts = [p.strip().lower() for p in path.split("/") if p.strip()]
        if not parts or len(parts) > 3 or any(not _safe_name(p) for p in parts):
            return False
        node = self.root
        for part in parts:
            nxt = next((c for c in node.children if c.name == part), None)
            if nxt is None:
                nxt = TreeNode(part, desc if part == parts[-1] else "")
                node.children.append(nxt)
            node = nxt
        return True

    def remove_path(self, path: str) -> bool:
        parts = [p for p in path.split("/") if p]
        if len(parts) < 2:
            return False  # never remove the root's whole trunk in one shot
        parent = self.find("/".join(parts[:-1]))
        if parent is None:
            return False
        before = len(parent.children)
        parent.children = [c for c in parent.children if c.name != parts[-1]]
        return len(parent.children) < before

    def rename(self, path: str, new_name: str) -> bool:
        node = self.find(path)
        if node is None or not _safe_name(new_name.strip().lower()):
            return False
        node.name = new_name.strip().lower()
        return True

    # ---- web payload ----
    def web_json(self, docs: list[Doc], books: list[Book]) -> dict:
        """Tree JSON for the PWA: counts, doc/book refs per node."""
        by_path_docs: dict[str, list[Doc]] = {}
        for d in docs:
            by_path_docs.setdefault(d.path or UNSORTED, []).append(d)
        by_path_books: dict[str, list[Book]] = {}
        for b in books:
            by_path_books.setdefault(b.path or UNSORTED, []).append(b)

        def build(node: TreeNode, prefix: str = "") -> dict:
            p = "" if node is self.root else node.path(prefix)
            ddocs = by_path_docs.get(p, [])
            bbooks = by_path_books.get(p, [])
            kids = [build(c, p) for c in node.children]
            return {
                "name": node.name,
                "path": p,
                "desc": node.desc,
                "children": kids,
                "stats": {
                    "docs_total": len(ddocs) + sum(k["stats"]["docs_total"] for k in kids),
                    "docs_own": len(ddocs),
                    "books_total": len(bbooks) + sum(k["stats"]["books_total"] for k in kids),
                    "books_own": len(bbooks),
                },
                "docs": [
                    {
                        "key": d.key,
                        "source": d.source,
                        "title": d.title,
                        "at": d.at,
                        "url": d.url,
                        "snippet": (d.text or "")[:220],
                    }
                    for d in ddocs
                ],
                "books": [
                    {"title": b.title, "author": b.author, "rating": b.rating, "shelves": shelf_list(b.shelves)}
                    for b in bbooks
                ],
            }

        return build(self.root)


def _node_from_payload(raw: dict, depth: int) -> TreeNode | None:
    name = str(raw.get("name", "")).strip().lower()
    if not _safe_name(name) or depth > 3:
        return None
    node = TreeNode(name, str(raw.get("desc", ""))[:200])
    for child in raw.get("children", []) or []:
        sub = _node_from_payload(child, depth + 1)
        if sub:
            node.children.append(sub)
    return node


def _node_to_dict(node: TreeNode) -> dict:
    out: dict = {"name": node.name}
    if node.desc:
        out["desc"] = node.desc
    if node.children:
        out["children"] = [_node_to_dict(c) for c in node.children]
    return out


def _safe_name(name: str) -> bool:
    import re

    return bool(re.fullmatch(r"[a-z0-9][a-z0-9 -]{0,28}", name))
