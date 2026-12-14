"""Validate KG files against ontology/shapes.ttl and count results per shape.

    python pipeline/validate_kg.py kg_build/xai_explanations_mapped.ttl [more.ttl ...]
    python pipeline/validate_kg.py --json out.json a.ttl b.ttl

All given files are loaded into one data graph (so cross-file links, e.g. attribution ->
observation, are checked when both files are given). meteorology_v1.ttl is merged in. pyshacl holds everything in memory: use it on slices, not on the full
station archive.
"""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

from pyshacl import validate
from rdflib import Graph, Namespace, URIRef
from rdflib.namespace import RDF, SH

HERE = Path(__file__).resolve().parent
SHP = Namespace("https://w3id.org/twinodis/shapes#")


def shape_name(shapes: Graph, shape) -> str:
    """Readable name: the node shape it belongs to, plus the property path if any."""
    if isinstance(shape, URIRef):
        return shape.split("#")[-1]
    path = shapes.value(shape, SH.path)
    owner = shapes.value(None, SH.property, shape) or shapes.value(None, SH.sparql, shape)
    owner_name = owner.split("#")[-1] if isinstance(owner, URIRef) else "?"
    return f"{owner_name} / {shapes.qname(path) if path else 'sparql'}"


DECIMAL_LITERAL = re.compile(r'"([^"]*)"\^\^(?:xsd:decimal|<http://www\.w3\.org/2001/XMLSchema#decimal>)')
DECIMAL_LEXICAL = re.compile(r"^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)$")


def ill_typed_decimals(files: list[Path]) -> tuple[int, str]:
    """Count xsd:decimal literals whose lexical form is invalid (e.g. "2.7e-05"). rdflib parses such
    literals into numbers, so SHACL run through pyshacl cannot see them; stricter stores (Oxigraph)
    treat them as ill-typed and every ABS/MAX/AVG over them fails."""
    n, example = 0, ""
    for f in files:
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                for lex in DECIMAL_LITERAL.findall(line):
                    if not DECIMAL_LEXICAL.match(lex):
                        n += 1
                        example = example or f"{f.name}: {lex!r}"
    return n, example


def run(files: list[Path]) -> dict:
    bad_decimals, bad_example = ill_typed_decimals(files)
    data = Graph()
    for f in files:
        data.parse(f, format="turtle")
    # The ontology is merged into the data graph: sh:class needs its rdf:type and
    # rdfs:subClassOf triples, and pyshacl's ont_graph is not mixed in with inference="none".
    data.parse(HERE.parent / "ontology" / "meteorology_v1.ttl", format="turtle")
    shapes = Graph().parse(HERE.parent / "ontology" / "shapes.ttl", format="turtle")
    conforms, report, _ = validate(data, shacl_graph=shapes, inference="none",
                                   advanced=True, allow_warnings=True)
    if not isinstance(report, Graph):  # pyshacl returns ValidationFailure when the shapes are invalid
        raise SystemExit(f"SHACL validation failed to run: {getattr(report, 'message', report)}")
    counts = Counter()
    examples = {}
    if bad_decimals:
        conforms = False
        counts[("LexicalForm / xsd:decimal", "Violation")] = bad_decimals
        examples[("LexicalForm / xsd:decimal", "Violation")] = f"ill-typed xsd:decimal, e.g. {bad_example}"
    for r in report.subjects(RDF.type, SH.ValidationResult):
        src = report.value(r, SH.sourceShape)
        # SPARQL constraints report the node shape as source; property shapes report the bnode.
        key = (shape_name(shapes, src), report.value(r, SH.resultSeverity).split("#")[-1])
        counts[key] += 1
        examples.setdefault(key, str(report.value(r, SH.resultMessage) or ""))
    return {"files": [str(f) for f in files], "triples": len(data), "conforms": conforms,
            "results": [{"shape": k[0], "severity": k[1], "count": n, "example": examples[k]}
                        for k, n in sorted(counts.items())]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--json", type=Path, help="Also write the summary as JSON.")
    args = parser.parse_args()
    out = run(args.files)
    print(f"{out['triples']} triples, conforms={out['conforms']}")
    for r in out["results"]:
        print(f"  {r['count']:6d}  {r['severity']:9s}  {r['shape']}  -- {r['example'][:110]}")
    if args.json:
        args.json.write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
