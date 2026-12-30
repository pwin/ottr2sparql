"""Names for RDF terms in tests, as SemOps System's HOLOS terms."""

from __future__ import annotations

from semops_system import holos


class Namespace:
    """``ns.name`` and ``ns["name"]`` are the IRI ``ns`` + name."""

    def __init__(self, base: str) -> None:
        self.base = base

    def __getattr__(self, name: str) -> holos.IRI:
        if name.startswith("__"):
            raise AttributeError(name)
        return holos.IRI(self.base + name)

    def __getitem__(self, name: str) -> holos.IRI:
        return holos.IRI(self.base + name)


RDF = Namespace("http://www.w3.org/1999/02/22-rdf-syntax-ns#")
RDFS = Namespace("http://www.w3.org/2000/01/rdf-schema#")
XSD = Namespace("http://www.w3.org/2001/XMLSchema#")
SH = Namespace("http://www.w3.org/ns/shacl#")


def lit(value: str, lang: str | None = None, datatype: holos.IRI | str | None = None) -> holos.Literal:
    if lang:
        return holos.Literal(value, language=lang)
    if datatype is not None:
        return holos.Literal(value, datatype=datatype)
    return holos.Literal(value)
