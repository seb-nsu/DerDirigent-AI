"""Knowledge graph from journal and lessons (DI-61).

The graph comes only from what is written down anyway: the journal
with its hash chain, the state folded from it and ``lessons.jsonl``. It is
not stored but rebuilt when needed; so it cannot differ from the
journal. No model builds or rates it.

Nodes (``kind:key``):

- ``package:P-001``
- ``file:src/calculator.py``
- ``finding:P-001/R-03``
- ``lesson:L-01``
- ``word:timezone`` (keyword)

Edges:

- ``changes``: package → file (a step with a commit changed the file)
- ``found_in``: finding → package
- ``concerns``: finding → file, lesson → file (location or ``place``)
- ``arose_from``: lesson → finding (the evidence names package and id)
- ``used_in``: lesson → package (the code put it into an assignment)
- ``keyword``: lesson → word, package → word

For the choice of lessons, ``neighbors`` gives each lesson a bonus when
it is linked to the package through a file (DI-61, K3).
"""

from __future__ import annotations

import fnmatch
import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import lessons

if TYPE_CHECKING:
    from .backlog import Package
    from .machine import Machine

FORMAT = 1
EDGES = ("changes", "found_in", "concerns", "arose_from", "used_in", "keyword")
# Bonus for a lesson linked to the package through a file
NEIGHBOR_BONUS = 2
_FILE = re.compile(r"^[\w.\-/]+\.[\w]+$|^[\w.\-]+/[\w.\-/]+$")


@dataclass
class Graph:
    nodes: dict[str, dict[str, Any]] = field(default_factory=dict)
    edges: list[tuple[str, str, str]] = field(default_factory=list)

    def nodes_new(self, kind: str, keys: str, **specs: Any) -> str:
        key_id = f"{kind}:{keys}"
        entry = self.nodes.setdefault(key_id, {"id": key_id, "kind": kind, "name": keys})
        entry.update({k: v for k, v in specs.items() if v not in (None, "", [])})
        return key_id

    def edge(self, of: str, kind: str, after: str) -> None:
        if (of, kind, after) not in self.edges:
            self.edges.append((of, kind, after))

    def targets(self, of: str, kind: str | None = None) -> list[str]:
        return [n for v, a, n in self.edges if v == of and (kind is None or a == kind)]

    def sources(self, after: str, kind: str | None = None) -> list[str]:
        return [v for v, a, n in self.edges if n == after and (kind is None or a == kind)]

    def as_data(self) -> dict[str, Any]:
        return {"format": FORMAT, "nodes": sorted(self.nodes.values(), key=lambda k: k["id"]),
                "edges": [{"from": v, "kind": a, "to": n} for v, a, n in self.edges]}

    def json(self) -> str:
        return json.dumps(self.as_data(), ensure_ascii=False, indent=2, sort_keys=True)

    def mermaid(self, without_words: bool = True) -> str:
        """Mermaid source; keywords quickly make the picture unreadable and are therefore usually left out."""
        shapes = {"package": ('["', '"]'), "file": ('[/"', '"/]'), "finding": ('{{"', '"}}'),
                  "lesson": ('(["', '"])'), "word": ('(("', '"))')}
        names: dict[str, str] = {}
        lines = ["flowchart LR"]
        for key_id, k in sorted(self.nodes.items()):
            if without_words and k["kind"] == "word":
                continue
            names[key_id] = f"n{len(names)}"
            on, to = shapes.get(k["kind"], ('["', '"]'))
            text = k["name"] if k["kind"] != "lesson" else f"{k['name']}: {str(k.get('applies') or '')[:60]}"
            text = re.sub(r'["<>`]', "'", text)
            lines.append(f"  {names[key_id]}{on}{text}{to}")
        for of, kind, after in self.edges:
            if of in names and after in names:
                lines.append(f"  {names[of]} -- {kind} --> {names[after]}")
        for kind, color in (("lesson", "#e6f4ea,stroke:#2e7d32"), ("finding", "#fdecea,stroke:#c62828"),
                           ("package", "#e8f0fe,stroke:#4a6fa5")):
            members = [names[k] for k, v in self.nodes.items() if v["kind"] == kind and k in names]
            if members:
                lines.append(f"  classDef {kind} fill:{color};")
                lines.append(f"  class {','.join(members)} {kind};")
        return "\n".join(lines)


def _file(text: str) -> str:
    """File from a location like ``src/a.py:12`` or ``a.py#L3``; empty if it is none."""
    part = re.split(r"[:#(\s]", str(text or "").strip(), maxsplit=1)[0]
    if not part or part.startswith(("docs/flow", ".dirigent-notes")) or not _FILE.match(part):
        return ""
    return part


def build(machine: "Machine", with_words: bool = True) -> Graph:
    """Builds the graph; a journal with a broken hash chain raises DirigentError on reading."""
    g = Graph()
    events = machine.events()
    state = machine.state()
    snapshot = lessons.snapshot(machine.project)
    for e in events:
        package = e.get("package")
        if not package:
            continue
        p = g.nodes_new("package", package)
        if e.get("kind") == "step_finished" and e.get("commit"):
            for path in e.get("paths") or []:
                g.edge(p, "changes", g.nodes_new("file", path))
        if e.get("kind") == "lessons_chosen":
            for key_id in e.get("lessons") or []:
                g.edge(g.nodes_new("lesson", key_id), "used_in", p)
    findings: dict[tuple[str, str], str] = {}
    for package_id, ps in (state.get("packages") or {}).items():
        for finding in (ps.get("findings") or {}).values():
            key_id = str(finding.get("key_id") or "")
            if not key_id:
                continue
            b = g.nodes_new("finding", f"{package_id}/{key_id}", status=finding.get("status"),
                             cause=finding.get("cause"), case=str(finding.get("case") or "")[:200])
            findings[(package_id, key_id)] = b
            g.edge(b, "found_in", g.nodes_new("package", package_id))
            file = _file(finding.get("location"))
            if file:
                g.edge(b, "concerns", g.nodes_new("file", file))
    for key_id, entry in sorted(snapshot.items()):
        lk = g.nodes_new("lesson", key_id, status=entry.get("status"), applies=entry.get("applies"),
                          source=entry.get("source"))
        if entry.get("place"):
            g.edge(lk, "concerns", g.nodes_new("file", str(entry["place"])))
        evidence = str(entry.get("evidence") or "")
        for (package_id, finding_key_id), b in findings.items():
            if re.search(rf"(?<![\w-]){re.escape(package_id)}\s+{re.escape(finding_key_id)}(?![\w-])", evidence):
                g.edge(lk, "arose_from", b)
                for file in g.targets(b, "concerns"):
                    g.edge(lk, "concerns", file)
        if with_words:
            for word in entry.get("keywords") or []:
                g.edge(lk, "keyword", g.nodes_new("word", str(word)))
    if with_words:
        try:
            packages = {p.id: p for p in machine.packages()}
        except Exception:  # Backlog missing or broken: graph without package keywords
            packages = {}
        for key_id, k in list(g.nodes.items()):
            package = packages.get(k["name"]) if k["kind"] == "package" else None
            if package is not None:
                for word in lessons.keywords(f"{package.story} {' '.join(package.criteria)}", 8):
                    g.edge(key_id, "keyword", g.nodes_new("word", word))
    return g


def package_files(g: Graph, package: "Package") -> set[str]:
    """Files that belong to the package: changed, in its area or named in the text."""
    files = {n.split(":", 1)[1] for n in g.targets(f"package:{package.id}", "changes")}
    text = f"{package.story} {' '.join(package.criteria)}"
    for key_id, k in g.nodes.items():
        if k["kind"] != "file":
            continue
        name = k["name"]
        if any(fnmatch.fnmatch(name, pattern) for pattern in package.area) or re.search(
                rf"(?<![\w/.-]){re.escape(name)}(?![\w/-])", text):
            files.add(name)
    return files


def neighbors(g: Graph, package: "Package") -> dict[str, int]:
    """Bonus per lesson that concerns a file of the package (directly or through its finding)."""
    files = {f"file:{d}" for d in package_files(g, package)}
    bonus: dict[str, int] = {}
    for key_id, k in g.nodes.items():
        if k["kind"] == "lesson" and files & set(g.targets(key_id, "concerns")):
            bonus[k["name"]] = NEIGHBOR_BONUS
    return bonus


def summary(g: Graph) -> list[dict[str, Any]]:
    """Per lesson its links, for the command line and the overview."""
    lines = []
    for key_id, k in sorted(g.nodes.items()):
        if k["kind"] != "lesson":
            continue
        name = lambda n: n.split(":", 1)[1]  # noqa: E731
        lines.append({
            "lesson": k["name"], "status": k.get("status", ""), "applies": k.get("applies", ""),
            "files": sorted(name(n) for n in g.targets(key_id, "concerns")),
            "findings": sorted(name(n) for n in g.targets(key_id, "arose_from")),
            "used_in": sorted(name(n) for n in g.targets(key_id, "used_in")),
        })
    return lines
