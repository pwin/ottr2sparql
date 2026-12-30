"""RDF graphs on SemOps System's HOLOS: what ottr-tarql builds, reads, compares and writes.

A :class:`Graph` is a set of triples in an in-memory HOLOS store, with the prefixes it is
written with. HOLOS keeps every lexical form as written (``"1"^^xsd:boolean`` stays ``"1"``,
``"...Z"`` stays ``"...Z"``) and reads ``"x"`` and ``"x"^^xsd:string`` as the one literal they
are in RDF 1.1, so nothing here has to undo a normalisation.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from pathlib import Path

from semops_system import holos

from .terms import RDF, XSD, BNode, IRI, Literal

XSD_STRING = XSD + "string"
RDF_LANG_STRING = RDF + "langString"

Term = holos.IRI | holos.BlankNode | holos.Literal


class Graph:
    """A set of triples, held in a HOLOS store, and the prefixes to write it with."""

    def __init__(self) -> None:
        self.store = holos.Store()
        self.prefixes: dict[str, str] = {}
        self._fresh = itertools.count()

    # ------------------------------------------------------------------ building

    def bind(self, prefix: str, namespace: str, override: bool = True) -> None:
        if override or prefix not in self.prefixes:
            self.prefixes[prefix] = namespace

    def bnode(self) -> holos.BlankNode:
        """A blank node no other in this graph has."""
        return holos.BlankNode(f"ottr{next(self._fresh)}")

    def add(self, triple: tuple[Term, Term, Term]) -> None:
        s, p, o = triple
        self.store.add(s, p, o)

    def remove(self, triple: tuple[Term | None, Term | None, Term | None]) -> None:
        """Remove the triples matching a pattern, ``None`` matching anything."""
        if not any(isinstance(t, holos.BlankNode) for t in triple):
            pattern = " ".join(t.n3() if t is not None else f"?v{i}" for i, t in enumerate(triple))
            self.store.update(f"DELETE WHERE {{ {pattern} }}")
            return
        # SPARQL cannot name one blank node, so the graph is rebuilt without the matches.
        gone = set(self.store.triples(*triple))
        kept = [t for t in self.store.triples() if t not in gone]
        self.store = holos.Store()
        for t in kept:
            self.add(t)

    def list(self, items: list[Term]) -> Term:
        """An RDF list of ``items``, as its head (``rdf:nil`` when empty)."""
        head: Term = holos.IRI(RDF + "nil")
        for item in reversed(items):
            node = self.bnode()
            self.add((node, holos.IRI(RDF + "first"), item))
            self.add((node, holos.IRI(RDF + "rest"), head))
            head = node
        return head

    def parse(self, source: str | Path | None = None, *, data: str | None = None, format: str | None = None) -> Graph:
        """Read a file, or ``data``, into the graph. The format is the file's, or Turtle."""
        if data is not None:
            self.store.load_text(data, format=format or "turtle")
        else:
            self.store.load(str(source), format=format)
        return self

    # ------------------------------------------------------------------ reading

    def __len__(self) -> int:
        return len(self.store)

    def __iter__(self) -> Iterator[tuple[Term, Term, Term]]:
        return iter(self.store.triples())

    def __contains__(self, triple: tuple[Term | str | None, ...]) -> bool:
        s, p, o = triple
        return bool(self.store.triples(s, p, o))

    def triples(self, s=None, p=None, o=None) -> list[tuple[Term, Term, Term]]:
        """The triples matching a pattern, given as three arguments or as one tuple."""
        if isinstance(s, tuple) and p is None and o is None:
            s, p, o = s
        return self.store.triples(s, p, o)

    def subjects(self, p=None, o=None) -> list[Term]:
        return self.store.subjects(p, o)

    def objects(self, s=None, p=None) -> list[Term]:
        return self.store.objects(s, p)

    def value(self, s=None, p=None, o=None):
        return self.store.value(s, p, o)

    # ------------------------------------------------------------------ writing

    def serialize(self, format: str = "turtle") -> str:
        """The graph as N-Triples (``"nt"``) or Turtle, laid out for reading: a blank node used
        once is written in place as ``[ ... ]``, and a list as ``( ... )``."""
        if format in ("nt", "ntriples"):
            return self.store.serialize(format="ntriples")
        try:  # TEMPORARY until semops-system 0.38.0: drop the fallback and pin it
            return self.store.serialize(format="turtle", prefixes=self.prefixes, pretty=True)
        except TypeError:
            return self.store.serialize(format="turtle", prefixes=self.prefixes)

    def canonical(self) -> str:
        """RDFC-1.0 canonical N-Quads: the same text for the same graph, whatever its blank
        nodes are called."""
        return self.store.serialize(format="nquads", canonical=True)

    def isomorphic(self, other: Graph) -> bool:
        return self.canonical() == other.canonical()


# ---------------------------------------------------------------------- terms


def to_holos(t) -> Term:
    """An ottr-tarql term (:mod:`.terms`) as a HOLOS term, its lexical form as written."""
    if isinstance(t, IRI):
        return holos.IRI(t.value)
    if isinstance(t, BNode):
        return holos.BlankNode(t.label)
    if isinstance(t, Literal):
        if t.lang:
            return holos.Literal(t.lexical, language=t.lang)
        return holos.Literal(t.lexical, datatype=t.datatype) if t.datatype else holos.Literal(t.lexical)
    raise TypeError(t)


def from_holos(t) -> IRI | BNode | Literal:
    """A HOLOS term as an ottr-tarql term. A plain literal has no datatype, as in stOTTR."""
    if isinstance(t, holos.IRI):
        return IRI(t.value)
    if isinstance(t, holos.BlankNode):
        return BNode(t.label)
    if isinstance(t, holos.Literal):
        datatype = t.datatype.value
        if t.language or datatype in (XSD_STRING, RDF_LANG_STRING):
            return Literal(t.value, None, t.language)
        return Literal(t.value, datatype, None)
    raise TypeError(t)
