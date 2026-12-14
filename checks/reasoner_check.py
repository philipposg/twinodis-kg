"""OWL reasoner check of the MFAO ontology: consistency and unsatisfiable classes.

    python checks/reasoner_check.py [ontology.ttl]     # exit 0: consistent, no unsatisfiable class

Uses HermiT as bundled with owlready2 (PyPI; needs a Java runtime on PATH). The ontology's owl:imports
(SOSA, OWL-Time, GeoSPARQL, PROV-O) are not fetched: the check covers the axioms in the file itself, with
imported terms treated as plain declarations. The Turtle file is converted to RDF/XML with rdflib first,
because owlready2 does not read Turtle.

HermiT accepts only the OWL 2 datatype map, which lacks xsd:duration (range of mfao:loggingInterval). For the
check, xsd:duration ranges are replaced by rdfs:Literal in the in-memory copy (a weaker range, so it cannot hide
a class-level inconsistency); the script prints each replacement. The Pellet bundled with owlready2 0.51 needs
Java 25, so it is not used.
"""
import sys
import tempfile
import time
from pathlib import Path

from rdflib import Graph
from rdflib.namespace import OWL, RDFS, XSD

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str]) -> int:
    src = Path(argv[0]) if argv else ROOT / "ontology" / "meteorology_v1.ttl"
    import owlready2 as o2

    g = Graph().parse(src, format="turtle")
    g.remove((None, OWL.imports, None))  # check the file's own axioms, offline
    for s, p, _ in list(g.triples((None, None, XSD.duration))):
        g.remove((s, p, XSD.duration))
        g.add((s, p, RDFS.Literal))
        print(f"  for HermiT: {g.qname(s)} {g.qname(p)} xsd:duration -> rdfs:Literal (not in the OWL 2 datatype map)")
    with tempfile.TemporaryDirectory() as tmp:
        rdfxml = Path(tmp) / "ontology.owl"
        g.serialize(rdfxml, format="xml")
        world = o2.World()
        onto = world.get_ontology(rdfxml.as_uri()).load()
        n_classes = len(list(onto.classes()))
        t0 = time.time()
        try:
            with onto:
                o2.sync_reasoner_hermit(world, infer_property_values=False, debug=0)
        except o2.OwlReadyInconsistentOntologyError:
            print(f"{src.name}: HermiT: INCONSISTENT ({time.time() - t0:.1f} s)")
            return 1
        unsat = [c for c in world.inconsistent_classes() if c is not o2.Nothing]
    print(f"{src.name}: {len(g)} triples, {n_classes} classes; HermiT (owlready2 {o2.VERSION}): consistent, "
          f"{len(unsat)} unsatisfiable classes ({time.time() - t0:.1f} s)")
    for c in unsat:
        print(f"  unsatisfiable: {c.iri}")
    return 1 if unsat else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
