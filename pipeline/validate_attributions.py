"""SHACL-validate a large attribution export month by month.

A full-test-year export lifts to millions of triples, too many for pyshacl in one graph. Every shape on
the explanation layer looks at an attribution, its forecast and the observations it links to, so
validating each month's cases together with the station records they reference (plus one day before
the month, for lagged records) gives the same results as validating the whole layer.

    python pipeline/validate_attributions.py kg_build/exports/e046-precip-k1-logistic-combined.json \
        --workers 2 --json kg_build/val/attributions_e046.json
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bridge_attributions import lift  # noqa: E402
from validate_kg import run  # noqa: E402

MAPPERS = {"mesochorio": "map_mesochorio_to_rdf.py"}


def validate_month(month: str, exports: list[dict], station: str, tmp: Path) -> dict:
    d = tmp / month
    d.mkdir()
    subs = [dict(e, cases=[c for c in e["cases"] if c["reference_time"].startswith(month)]) for e in exports]
    subs = [x for x in subs if x["cases"]]
    times = [pd.Timestamp(s["time"]) for x in subs for c in x["cases"] for a in c["attributions"] for s in a["sources"]]
    times += [pd.Timestamp(c["valid_time"]) for x in subs for c in x["cases"]]
    start = (min(times) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    end = (max(times) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    pairs = []
    for n, x in enumerate(subs):
        p = d / f"export_{n}.json"
        p.write_text(json.dumps(x), encoding="utf-8")
        pairs.append((p, x))
    lift(pairs, d / "xai.ttl")
    subprocess.run([sys.executable, str(HERE / MAPPERS[station]), "--out-dir", str(d), "--start", start,
                    "--end", end, "--out", "station.ttl"], check=True, stdout=subprocess.DEVNULL)
    res = run([d / "station.ttl", d / "station_quality.ttl", d / "xai.ttl"])
    res["month"], res["cases"] = month, sum(len(x["cases"]) for x in subs)
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("exports", type=Path, nargs="+")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    exports = [json.loads(p.read_text(encoding="utf-8")) for p in a.exports]
    stations = {e["run"]["station"] for e in exports}
    assert len(stations) == 1, f"exports from several stations: {stations}"
    station = stations.pop()
    months = sorted({c["reference_time"][:7] for e in exports for c in e["cases"]})
    t0, results = time.time(), []
    with tempfile.TemporaryDirectory(dir=HERE.parent / "kg_build") as tmp, \
            ProcessPoolExecutor(a.workers) as pool:
        futs = [pool.submit(validate_month, m, exports, station, Path(tmp)) for m in months]
        for f in as_completed(futs):
            r = f.result()
            results.append(r)
            print(f"{r['month']}: {r['cases']} cases, {r['triples']} triples, conforms={r['conforms']} "
                  f"[{time.time() - t0:.0f} s]", flush=True)
    total, examples = Counter(), {}
    for r in results:
        for x in r["results"]:
            total[(x["shape"], x["severity"])] += x["count"]
            examples.setdefault((x["shape"], x["severity"]), x["example"])
    summary = {"exports": [str(p) for p in a.exports], "months": sorted(results, key=lambda r: r["month"]),
               "conforms": all(r["conforms"] for r in results),
               "results": [{"shape": k[0], "severity": k[1], "count": n, "example": examples[k]}
                           for k, n in sorted(total.items())]}
    print(f"all months conform: {summary['conforms']}")
    for x in summary["results"]:
        print(f"  {x['count']:8d}  {x['severity']:9s}  {x['shape']}  -- {x['example'][:90]}")
    if a.json:
        a.json.write_text(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
