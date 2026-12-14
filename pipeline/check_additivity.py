"""Additivity after export and after the RDF round-trip.

The exporter measures additivity before rounding (run.additivity_max_gap: base + sum of contributions vs the model's
logit, in float64). This script measures it on what is published:

  export     base_value + sum(contributions) vs logit(score), from the 9-decimal JSON, in exact decimal arithmetic
             (the score itself is rounded to 9 decimals, so the comparison is limited to cases with
             p(1-p) >= --min-pq and reported against the bound
                 pre_gap + (n+1) * 5e-10 + 5e-10 / (p(1-p)) + 5e-10 + eps / (1-p),
             where pre_gap is the exporter's own float gap (run.additivity_max_gap) and eps the relative precision
             of the score as the model computed it: 2^-23 for XGBoost, whose sigmoid runs in float32, 2^-52 otherwise.
             Near p = 1 the float32 term dominates: an error of one unit in the last place of p is eps/(1-p) in logit).
             Exports that carry the model's margin per case (`margin`, exporter since vocabulary 1.6.0) are checked
             against it instead, for every case: |base + sum - margin| <= pre_gap + (n+2) * 5e-10 (n contributions,
             the base value and the margin each rounded to 9 decimals); no case is skipped;
  round-trip the lifted Turtle is loaded into Oxigraph and SUM(xai:contributionValue) per forecast is compared
             with the decimal sum from the JSON: exact equality is required (xsd:decimal is exact in Oxigraph).

The lifted file is written to a temporary directory with bridge_attributions.lift; nothing is kept.

    python pipeline/check_additivity.py kg_build/exports/e046-*-sample.json kg_build/e013_attributions.json \
        --json kg_build/val/additivity.json
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
from decimal import Decimal, getcontext
from pathlib import Path

import pandas as pd
import pyoxigraph as ox

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bridge_attributions import XAI_DATA, check, lift, time_key  # noqa: E402

getcontext().prec = 50
HALF_ULP = Decimal("5e-10")
SUM_QUERY = """PREFIX xai: <https://w3id.org/twinodis/xai#>
SELECT ?f (SUM(?c) AS ?s) (COUNT(?c) AS ?n) WHERE { ?i xai:influences ?f ; xai:contributionValue ?c } GROUP BY ?f"""


SCORE_EPS = {"xgboost": 2.0 ** -23}


def export_gaps(ex: dict, min_pq: float) -> dict:
    worst, worst_ratio, checked, skipped, against_margin = Decimal(0), Decimal(0), 0, 0, 0
    pre_gap = Decimal(ex["run"].get("additivity_max_gap") or 0)
    eps = Decimal(SCORE_EPS.get(ex["run"]["model"], 2.0 ** -52))
    for c in ex["cases"]:
        if c.get("base_value") is None:
            return {"checked": 0, "reason": "no base_value in the export"}
        total = Decimal(str(c["base_value"])) + sum(Decimal(str(a["contribution"])) for a in c["attributions"])
        if c.get("margin") is not None:
            gap = abs(total - Decimal(str(c["margin"])))
            bound = pre_gap + (len(c["attributions"]) + 2) * HALF_ULP
            worst, worst_ratio, checked = max(worst, gap), max(worst_ratio, gap / bound), checked + 1
            against_margin += 1
            continue
        p = float(c["score"])
        if p * (1 - p) < min_pq:
            skipped += 1
            continue
        gap = abs(total - Decimal(math.log(p / (1 - p))))
        bound = (pre_gap + (len(c["attributions"]) + 1) * HALF_ULP + HALF_ULP / Decimal(p * (1 - p)) + HALF_ULP
                 + eps / Decimal(1 - p))
        worst, worst_ratio, checked = max(worst, gap), max(worst_ratio, gap / bound), checked + 1
    return {"checked": checked, "against_margin": against_margin, "skipped_extreme_scores": skipped,
            "max_gap": float(worst),
            "max_gap_over_bound": float(worst_ratio), "within_bound": worst_ratio <= 1}


def round_trip(path: Path, ex: dict, tmp: Path) -> dict:
    ttl = tmp / "layer.ttl"
    lift([(path, ex)], ttl)
    store = ox.Store()
    store.bulk_load(path=str(ttl), format=ox.RdfFormat.TURTLE)
    rdf = {str(r["f"].value): (Decimal(r["s"].value), int(r["n"].value)) for r in store.query(SUM_QUERY)}
    base = f"{XAI_DATA}{ex['run']['id']}/"
    mismatched, missing = 0, 0
    for c in ex["cases"]:
        key = f"{base}forecast_{time_key(pd.Timestamp(c['reference_time']))}"
        want = sum((Decimal(str(a["contribution"])) for a in c["attributions"]), Decimal(0))
        got = rdf.get(key)
        if got is None:
            missing += 1
        elif got[0] != want or got[1] != len(c["attributions"]):
            mismatched += 1
    return {"forecasts": len(ex["cases"]), "rdf_forecasts": len(rdf), "missing": missing,
            "sum_mismatches": mismatched, "exact": missing == 0 and mismatched == 0}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("exports", type=Path, nargs="+")
    ap.add_argument("--min-pq", type=float, default=1e-6)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    report, ok = [], True
    for p in a.exports:
        t0 = time.time()
        ex = json.loads(p.read_text(encoding="utf-8"))
        check(ex, p)
        rec = {"run": ex["run"]["id"], "pre_rounding_gap": ex["run"].get("additivity_max_gap"),
               "export": export_gaps(ex, a.min_pq)}
        with tempfile.TemporaryDirectory() as tmp:
            rec["round_trip"] = round_trip(p, ex, Path(tmp))
        rec["pass"] = rec["round_trip"]["exact"] and rec["export"].get("within_bound", True)
        rec["seconds"] = round(time.time() - t0, 1)
        ok &= rec["pass"]
        report.append(rec)
        e = rec["export"]
        print(f"{rec['run']}: export {e.get('checked')} cases, max gap {e.get('max_gap', float('nan')):.3g} "
              f"(x{e.get('max_gap_over_bound', float('nan')):.3g} of the bound); round-trip "
              f"{'exact' if rec['round_trip']['exact'] else 'MISMATCH'} ({rec['round_trip']['forecasts']} forecasts) "
              f"{'PASS' if rec['pass'] else 'FAIL'} [{rec['seconds']} s]", flush=True)
    print("ALL PASS" if ok else "FAILURES")
    if a.json:
        a.json.write_text(json.dumps(report, indent=1))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
