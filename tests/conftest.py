import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from semops_system import holos

from ottr_tarql.literals import canonical_lexical
from ottr_tarql.ottr import render_document
from ottr_tarql.rdf import Graph

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures"
LUTRA = ROOT / "tools" / "lutra.jar"
EXAMPLE = ROOT / "examples" / "oxigen"
OXI_GEN = os.environ.get("OXI_GEN") or shutil.which("oxi_gen")

# TARQL fixtures with the CSV used to exercise them
CASES = {
    "oxigen/escaped_chars.rq": ("oxigen/escaped_chars.csv", True),
    "oxigen/optional_field.rq": ("oxigen/optional_field.csv", True),
    "oxigen/quoted_empty.rq": ("oxigen/quoted_empty.csv", True),
    "oxigen/successor_field.rq": ("oxigen/successor_field.csv", True),
    "oxigen/with_dup.rq": ("oxigen/data_100.csv", True),
    "oxigen/splitfuncs.rq": ("oxigen/split.csv", False),
    "extra/people.rq": ("extra/people.csv", True),
    "extra/orgs.rq": ("extra/orgs.csv", True),
    "extra/constants.rq": ("extra/constants.csv", True),
    "extra/bound.rq": ("extra/bound.csv", True),
}


def lutra_available() -> bool:
    return LUTRA.exists() and shutil.which("java") is not None


def lutra_expand(library_dir: Path, prefixes, instances) -> Graph:
    """Expand instances with the reference implementation."""
    with tempfile.TemporaryDirectory() as tmp:
        inst = Path(tmp) / "instances.stottr"
        out = Path(tmp) / "out.ttl"
        inst.write_text(render_document([], prefixes, instances), encoding="utf8")
        r = subprocess.run(
            ["java", "-jar", str(LUTRA), "-m", "expand", "-l", str(library_dir), "-L", "stottr", "-e", "stottr",
             "-I", "stottr", "-O", "wottr", "-o", str(out), "--haltOn", "ERROR", str(inst)],
            capture_output=True, text=True, timeout=300,
        )
        assert r.returncode == 0 and out.exists(), r.stdout + r.stderr
        return Graph().parse(out, format="turtle")


def lutra_lint(library_dir: Path) -> str:
    """Lint a template library with the reference implementation; return its report."""
    r = subprocess.run(
        ["java", "-jar", str(LUTRA), "-m", "lint", "-l", str(library_dir), "-L", "stottr", "-e", "stottr"],
        capture_output=True, text=True, timeout=300,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout + r.stderr


def oxigen(query_text: str, csv: Path, header: bool, tmp: Path) -> Graph:
    """Run a query over a CSV file with the real oxi-gen binary; literals keep oxi-gen's forms."""
    q, out = tmp / "q.rq", tmp / "out.nt"
    q.write_text(query_text, encoding="utf8")
    args = [OXI_GEN, "-q", str(q), "-i", str(csv), "-o", str(out), "--ntriples"]
    if not header:
        args.append("-H")
    r = subprocess.run(args, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    return Graph().parse(out, format="ntriples")


def assert_same(expected: Graph, actual: Graph):
    """Graph isomorphism: the same terms, lexical forms included, up to blank node names.
    Compared as RDFC-1.0 canonical N-Quads, which HOLOS writes."""
    e, a = expected.canonical().splitlines(), actual.canonical().splitlines()
    if e != a:
        only_e, only_a = sorted(set(e) - set(a)), sorted(set(a) - set(e))
        pytest.fail("graphs differ\nonly expected:\n" + "\n".join(only_e) + "\nonly actual:\n" + "\n".join(only_a))


def by_value(g: Graph) -> Graph:
    """``g`` with every typed literal written in its datatype's canonical form, so that two
    graphs compare by value: ``"5000.00"^^xsd:decimal`` and ``"5000"^^xsd:decimal`` are one
    value, as ``"0"`` and ``"false"`` are one ``xsd:boolean``."""
    out = Graph()
    for s, p, o in g:
        if isinstance(o, holos.Literal) and not o.language:
            canonical = canonical_lexical(o.datatype.value, o.value)
            if canonical is not None and canonical != o.value:
                o = holos.Literal(canonical, datatype=o.datatype.value)
        out.add((s, p, o))
    return out


def assert_same_value(expected: Graph, actual: Graph):
    """As :func:`assert_same`, with literals compared by value rather than as written."""
    assert_same(by_value(expected), by_value(actual))


# Cells that are, or are almost, numbers, booleans and date-times. Left out: values that
# crash oxi-gen (a year of 19 or more digits in an xsd:dateTime) and STRDT to derived
# integer types or xsd:dateTimeStamp, which oxi-gen retypes as xsd:integer / xsd:dateTime.
LITERAL_CELLS = [
    "007", "+7", "-0", "7.0", " 7 ", "5000.00", "0.50", "+1.50", "-0.0", ".5", "5.", "1e3", "1.5E3", "1.0e0",
    "-1.25E-2", "INF", "-INF", "NaN", "1", "0", "true", "false", "TRUE", "yes", "2019-03-01T09:30:00Z",
    "2019-03-01T09:30:00+00:00", "2019-03-01T09:30:00-00:00", "2019-03-01T09:30:00.250Z", "2019-03-01T09:30:00.0Z",
    "2019-03-01T09:30:00", "2019-03-01T24:00:00", "2019-03-01T09:30:00+01:00", "2019-02-30T00:00:00", "2019-03-01",
    "2019-03-01+00:00", "09:30:00.500Z", "0998", "-0044", "P1Y2M", "PT1.50S", "abc",
]
STRDT_TYPES = ["integer", "decimal", "double", "float", "boolean", "dateTime", "date", "time", "gYear", "duration", "string"]
CAST_TYPES = ["integer", "decimal", "double", "float", "boolean", "dateTime", "string"]


def literal_cells_csv(tmp: Path) -> Path:
    """LITERAL_CELLS as a CSV file, one numbered row each."""
    csv = tmp / "cells.csv"
    csv.write_text("n,v\n" + "".join(f'{i},"{v}"\n' for i, v in enumerate(LITERAL_CELLS)), encoding="utf8")
    return csv


def literal_query(strdt: list[str], casts: list[str]) -> str:
    """A query typing each cell with STRDT to each of ``strdt`` and casting it to each of ``casts``."""
    template = [f"?r ex:s_{t} ?s_{t} ." for t in strdt] + [f"?r ex:c_{t} ?c_{t} ." for t in casts]
    binds = [f"BIND(STRDT(?v, xsd:{t}) AS ?s_{t})" for t in strdt] + [f"BIND(xsd:{t}(?v) AS ?c_{t})" for t in casts]
    return (
        "PREFIX ex: <http://example.com/ns#>\nPREFIX xsd: <http://www.w3.org/2001/XMLSchema#>\n"
        "CONSTRUCT {\n" + "\n".join(template) + "\n}\nWHERE {\n  BIND(IRI(CONCAT(str(ex:), ?n)) AS ?r)\n  "
        + "\n  ".join(binds) + "\n}\n"
    )


needs_lutra = pytest.mark.skipif(not lutra_available(), reason="java or tools/lutra.jar not available")
needs_oxigen = pytest.mark.skipif(not OXI_GEN, reason="set OXI_GEN to an oxi-gen binary to run these tests")
