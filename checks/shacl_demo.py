"""SHACL validation (ontology/shapes.ttl, pyshacl) of the demo output, plus a deliberately broken variant.

    python demo/run_demo.py --keep out
    python checks/shacl_demo.py out            # exit 0: the demo graph conforms and the broken one does not

pyshacl holds everything in memory and runs the SPARQL constraints once per focus node, so the full demo graph
(about 510,000 triples) takes too long for CI (not finished after 15 min on a 4-core laptop). The check validates a
slice, lifted by the same code as the demo: from each of the four exports, the first --cases cases plus every case
with a masked source (bridge_attributions.lift), and the station records those cases refer to (reference, valid and
source times; station_lifting.lift_station_frame on the demo CSV), so every attribution link resolves.

Broken variant, made from the same slice graph:
- one masked attribution loses its xai:refersToObservation link and keeps xai:maskedObservation
  (shp:MaskedSubsetShape, Violation);
- one contribution is raised by 1 (shp:AdditivityShape, a Warning by design).
The check fails unless the broken variant does not conform and both shapes report it.
"""
import argparse
import json
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path

import pandas as pd
from rdflib import Graph, Literal, Namespace
from rdflib.namespace import XSD

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
from bridge_attributions import lift  # noqa: E402
from station_lifting import DATA_BASE, file_md5, lift_station_frame, quality_path  # noqa: E402
import validate_kg  # noqa: E402

XAI = Namespace("https://w3id.org/twinodis/xai#")


def slice_exports(src: Path, dst: Path, n: int) -> list[tuple[Path, dict]]:
    out = []
    for p in sorted(src.glob("demo-precip-*.json")):
        ex = json.loads(p.read_text(encoding="utf-8"))
        ex["cases"] = [c for i, c in enumerate(ex["cases"])
                       if i < n or any(s.get("masked") for a in c["attributions"] for s in a["sources"])]
        q = dst / p.name
        q.write_text(json.dumps(ex, sort_keys=True, separators=(",", ":")), encoding="utf-8")
        out.append((q, ex))
    return out


def station_slice(csv: Path, exports: list[tuple[Path, dict]], out: Path) -> int:
    times = {pd.Timestamp(t) for _, ex in exports for c in ex["cases"]
             for t in [c["reference_time"], c["valid_time"]] + [s["time"] for a in c["attributions"] for s in a["sources"]]}
    df = pd.read_csv(csv, parse_dates=["timestamp"])
    sub = df[df["timestamp"].isin(times)].reset_index(drop=True)
    lift_station_frame(sub, out, "demo", "Synthetic demo station", "demo_station.csv (slice for SHACL)",
                       file_md5(csv), source_iri=f"<{DATA_BASE}source/demo_station.csv>")
    return len(sub)


def break_graph(layers: Path, broken: Path) -> None:
    g = Graph().parse(layers, format="turtle")
    att, obs = next(iter(g.subject_objects(XAI.maskedObservation)))
    g.remove((att, XAI.refersToObservation, obs))
    att2, m = next((a, v) for a, v in g.subject_objects(XAI.contributionValue)
                   if (a, XAI.refersToObservation, None) in g)
    g.set((att2, XAI.contributionValue, Literal(Decimal(str(m)) + 1, datatype=XSD.decimal)))
    g.serialize(broken, format="turtle")


def report(name: str, r: dict, seconds: float) -> None:
    print(f"{name}: {r['triples']} triples, conforms={r['conforms']} ({seconds:.1f} s)")
    for x in r["results"]:
        print(f"  {x['count']:6d}  {x['severity']:9s}  {x['shape']}  -- {x['example'][:100]}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("demo_dir", type=Path, help="directory written by demo/run_demo.py --keep")
    ap.add_argument("--cases", type=int, default=25, help="leading cases per export to keep (default 25)")
    a = ap.parse_args()
    csv = a.demo_dir / "demo_station.csv"
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        ex = slice_exports(a.demo_dir, tmp, a.cases)
        layers = tmp / "demo_layers_slice.ttl"
        counts = lift(ex, layers, source=(f"<{DATA_BASE}source/demo_station.csv>", "demo_station.csv", file_md5(csv)))
        station = tmp / "demo_station_slice.ttl"
        records = station_slice(csv, ex, station)
        print(f"slice: {records} station records, {counts['forecasts']} forecasts, {counts['attributions']} attributions, "
              f"{counts['masked_links']} masked links")
        t0 = time.time()
        good = validate_kg.run([station, quality_path(station), layers])
        report("demo", good, time.time() - t0)
        if not good["conforms"]:
            print("FAIL: the demo output does not conform")
            ok = False

        broken = tmp / "demo_layers_broken.ttl"
        break_graph(layers, broken)
        t0 = time.time()
        bad = validate_kg.run([station, quality_path(station), broken])
        report("broken variant", bad, time.time() - t0)
        shapes = {x["shape"] for x in bad["results"]}
        if bad["conforms"]:
            print("FAIL: the broken variant conforms")
            ok = False
        for s in ("MaskedSubsetShape", "AdditivityShape"):
            if s not in shapes:
                print(f"FAIL: {s} did not report the broken variant")
                ok = False
    print("SHACL check:", "OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
