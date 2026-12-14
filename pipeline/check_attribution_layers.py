"""Lift attribution exports and run the per-layer checks.

For every export: lift it with bridge_attributions.py into --out-dir/xai_<run id>.ttl, then check
  - attributions = cases x features (from the export);
  - every xai:refersToObservation resolves in the station archive (--station-ttl);
  - no ill-typed xsd:decimal lexical form (validate_kg.ill_typed_decimals);
  - determinism: the export with cases and attributions shuffled lifts to the same file (apart from the
    export file's name and MD5).

    python pipeline/check_attribution_layers.py kg_build/exports/e046-*-combined.json \
        --out-dir kg_build/full_year --json kg_build/val/full_year_layers.json
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bridge_attributions import check, lift  # noqa: E402
from validate_kg import ill_typed_decimals  # noqa: E402

LINK = re.compile(r"xai:refersToObservation <([^>]+)>")
VOLATILE = ("dcterms:source", 'dcterms:identifier "md5:')


def station_observations(path: Path, ns: str) -> set[str]:
    obs = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("ex:obs_"):
                obs.add(ns + line.split()[0][3:])
    return obs


def stable_lines(path: Path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not any(v in line for v in VOLATILE):
                yield line


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("exports", type=Path, nargs="+")
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--station-ttl", type=Path, default=HERE.parent / "kg_build" / "mesochorio_mapped_full.ttl")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    a.out_dir.mkdir(parents=True, exist_ok=True)
    obs = station_observations(a.station_ttl, "https://w3id.org/twinodis/data/mesochorio/")
    report, ok = [], True
    for p in a.exports:
        t0 = time.time()
        ex = json.loads(p.read_text(encoding="utf-8"))
        check(ex, p)
        assert ex["run"]["station"] == "mesochorio"
        out = a.out_dir / f"xai_{ex['run']['id']}.ttl"
        counts = lift([(p, ex)], out)
        expected = sum(len(c["attributions"]) for c in ex["cases"])
        links = unresolved = 0
        with open(out, encoding="utf-8") as f:
            for line in f:
                m = LINK.search(line)
                if m:
                    links += 1
                    unresolved += m.group(1) not in obs
        bad_decimals, example = ill_typed_decimals([out])
        rng = random.Random(7)
        rng.shuffle(ex["cases"])
        for c in ex["cases"]:
            rng.shuffle(c["attributions"])
        with tempfile.TemporaryDirectory(dir=a.out_dir) as tmp:
            sp = Path(tmp) / "shuffled.json"
            sp.write_text(json.dumps(ex), encoding="utf-8")
            lift([(sp, ex)], Path(tmp) / "shuffled.ttl")
            deterministic = all(x == y for x, y in zip(stable_lines(out), stable_lines(Path(tmp) / "shuffled.ttl"))) \
                and sum(1 for _ in stable_lines(out)) == sum(1 for _ in stable_lines(Path(tmp) / "shuffled.ttl"))
        rec = {"run": ex["run"]["id"], "file": str(out), "bytes": out.stat().st_size, "cases": counts["forecasts"],
               "attributions": counts["attributions"], "expected_attributions": expected,
               "observation_links": links, "unresolved_links": unresolved, "ill_typed_decimals": bad_decimals,
               "deterministic": deterministic, "reproduced_ap": ex["run"]["reproduced_ap"],
               "metrics_ap": ex["run"]["metrics_ap"], "additivity_max_gap": ex["run"]["additivity_max_gap"],
               "seconds": round(time.time() - t0, 1)}
        rec["pass"] = (rec["attributions"] == expected and unresolved == 0 and bad_decimals == 0 and deterministic
                       and abs(rec["reproduced_ap"] - rec["metrics_ap"]) <= 1e-6)
        ok &= rec["pass"]
        report.append(rec)
        print(f"{rec['run']}: {rec['attributions']}/{expected} attributions, {links} links, {unresolved} unresolved, "
              f"{bad_decimals} ill-typed decimals, deterministic={deterministic}, {rec['bytes'] / 1e6:.0f} MB, "
              f"{'PASS' if rec['pass'] else 'FAIL'} [{rec['seconds']} s]", flush=True)
    print("ALL PASS" if ok else "FAILURES")
    if a.json:
        a.json.write_text(json.dumps(report, indent=1))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
