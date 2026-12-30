"""Execution helpers built on SemOps System.

* :func:`run_query` - run a TARQL query over CSV rows with tarka, SemOps System's TARQL
  engine, which reads and maps them as oxi-gen does: one solution per row, empty cells
  unbound, ``?ROWNUM``, the ``tarql:`` functions, oxi-gen's strict casts and its forms of
  typed literals.
* :func:`generate_instances` - turn CSV rows into stOTTR instances of a root template, from
  the solutions tarka finds for the composed query's WHERE clause.
* :func:`expand` - expand OTTR instances to triples (a convenience; Lutra is the reference
  implementation).
"""

from __future__ import annotations

import tempfile
from dataclasses import replace
from pathlib import Path

from semops_system import holos, tarka

from .compose import _Expander, compose
from .ottr import Instance, Library
from .rdf import Graph, from_holos, to_holos
from .sparql import Raw, TarqlQuery, serialize_query
from .terms import IRI, NONE, BNode, ListTerm, Var

TARQL_NAMESPACES = ("https://semanticarts.com/tarql/", "http://tarql.github.io/tarql#")

# What select_rows' query writes each solution as: one subject per row, one predicate per
# variable.
_ROW = "urn:ottr-tarql:row:"
_VAR = "urn:ottr-tarql:var:"


# ---------------------------------------------------------------------------- CSV


def parse_csv(text: str, delimiter: str = ",", quote: str = '"', escape: str = "\\") -> list[list[str]]:
    """Split CSV text the way the Rust ``csv`` crate does with oxi-gen's defaults:
    inside a quoted field ``escape`` takes the next character literally and a
    doubled quote is a quote; CR, LF and CRLF end a record; blank lines are skipped."""
    rows: list[list[str]] = []
    row: list[str] = []
    field: list[str] = []
    in_quotes, at_start = False, True
    started = False  # has the current record consumed anything?
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if in_quotes:
            if escape and c == escape and i + 1 < n:
                field.append(text[i + 1])
                i += 2
                continue
            if c == quote:
                if i + 1 < n and text[i + 1] == quote:
                    field.append(quote)
                    i += 2
                    continue
                in_quotes = False
            else:
                field.append(c)
            i += 1
            continue
        if c in "\r\n":
            if started:
                row.append("".join(field))
                rows.append(row)
            row, field, started, at_start = [], [], False, True
            i += 2 if c == "\r" and i + 1 < n and text[i + 1] == "\n" else 1
            continue
        started = True
        if c == delimiter:
            row.append("".join(field))
            field, at_start = [], True
        elif c == quote and at_start:
            in_quotes, at_start = True, False
        else:
            field.append(c)
            at_start = False
        i += 1
    if started:
        row.append("".join(field))
        rows.append(row)
    return rows


def read_csv(text: str, delimiter: str = ",", header: bool = True, quote: str = '"', escape: str = "\\") -> list[dict[str, str]]:
    rows = parse_csv(text, delimiter, quote, escape)
    if not rows:
        return []
    if header:
        cols, rows = [c.strip().replace('"', "") for c in rows[0]], rows[1:]
    else:
        letters = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
        cols = list(letters[: max(len(r) for r in rows)])
    return [dict(zip(cols, r)) for r in rows]


def write_csv(rows: list[dict[str, str]]) -> str:
    """Rows as CSV that tarka reads back as they are: a header of every column, in the order
    first seen, and every value quoted, a quote doubled and a backslash escaped."""
    columns: list[str] = []
    for r in rows:
        columns += [c for c in r if c not in columns]

    def cell(v: str) -> str:
        return '"' + v.replace("\\", "\\\\").replace('"', '""') + '"'

    lines = [",".join(cell(c) for c in columns)]
    lines += [",".join(cell(r.get(c, "")) for c in columns) for r in rows]
    return "\n".join(lines) + "\n"


def _run(query: TarqlQuery, rows: list[dict[str, str]]) -> str:
    """The query run over the rows by tarka, as N-Triples."""
    if not rows:
        return ""
    pm = query.prefixes.copy()
    if "tarql" not in pm.map:
        pm.add("tarql", TARQL_NAMESPACES[0])
    text = serialize_query(replace(query, prefixes=pm, dataset="", header=""))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "rows.csv"
        path.write_text(write_csv(rows), encoding="utf-8", newline="")
        return tarka.Mapping.tarql(text, query.name).run_csv(path, format="ntriples", strict=False) or ""


def run_query(query: TarqlQuery, rows: list[dict[str, str]]) -> Graph:
    """Evaluate a TARQL CONSTRUCT over CSV rows, as oxi-gen does, with tarka."""
    g = Graph()
    nt = _run(query, rows)
    if nt:
        g.parse(data=nt, format="ntriples")
    return g


def select_rows(query: TarqlQuery, rows: list[dict[str, str]]) -> list[dict[str, holos.IRI | holos.BlankNode | holos.Literal]]:
    """The WHERE clause's solutions, one per row in row order, each variable with the value
    tarka gives it.

    tarka maps rather than selects, so the query is rewritten to write each solution out:
    the row's own IRI as the subject, and a predicate per variable."""
    names = sorted(set(query.template_vars()) | query.where_vars() | {"ROWNUM"})
    row = Var("ottrTarqlRow")
    template = [(row, IRI(_VAR + v), Var(v)) for v in names]
    where = [*query.where, Raw(f'BIND(IRI(CONCAT("{_ROW}", STR(?ROWNUM))) AS ?{row.name})')]
    g = Graph()
    nt = _run(replace(query, triples=template, where=where), rows)
    if nt:
        g.parse(data=nt, format="ntriples")
    solutions: dict[int, dict] = {}
    for s, p, o in g:
        solutions.setdefault(int(s.value[len(_ROW):]), {})[p.value[len(_VAR):]] = o
    return [solutions[n] for n in sorted(solutions)]


# ---------------------------------------------------------------------------- OTTR instances


def generate_instances(lib: Library, template: str, rows: list[dict[str, str]]) -> list[Instance]:
    res = compose(lib, template)
    root = lib.get(lib.resolve(template))
    out = []
    for sol in select_rows(res.query, rows):
        args = [from_holos(sol[res.arg_vars[p.name]]) if res.arg_vars[p.name] in sol else NONE for p in root.params]
        out.append(Instance(root.iri, args))
    return out


def expand(lib: Library, instances: list[Instance]) -> Graph:
    """Expand instances to RDF. Blank nodes in different instances are distinct
    unless they share a label (stOTTR document scope)."""
    exp = _Expander(lib, lib.prefixes)
    for inst in instances:
        doc_scope = {("bnode", b.label): BNode("doc_" + b.label) for b in _bnodes(inst.args)}
        exp.instance(inst, doc_scope, frozenset(), 0)
    g = Graph()
    for s, p, o in exp.triples:
        g.add((to_holos(s), to_holos(p), to_holos(o)))
    return g


def _bnodes(terms):
    for t in terms:
        if isinstance(t, BNode):
            yield t
        elif isinstance(t, ListTerm):
            yield from _bnodes(t.items)
