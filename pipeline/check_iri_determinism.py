"""Prove that the lifted graph is a deterministic function of the input data.

Data policy: users who obtain the raw station files
from the owners must be able to regenerate the graph exactly, so that our published layers
(explanations, quality annotations) attach to it. That requires every IRI to be a function of
station, variable and timestamp (harvests: date and variety), never of row numbers or run order.

Every mapper is run twice through its normal command-line path:
  A  as is;
  B  in a separate process with a different time zone, locale and hash seed, and with the input
     rows shuffled and renumbered (as if the owners' file had rows in another order) before lifting (load_clean_station / read_excel are wrapped, so the mapper's own
     code is unchanged; the cleaned-CSV frame also gets its columns reversed, while Excel sheets keep
     row 0 and their column order because the mappers read them by layout).
Checks:
  1. A and B are byte-identical as whole files: both runs set the same SOURCE_DATE_EPOCH, which fixes
     prov:generatedAtTime (station_lifting.generation_time). The digest without that line is also reported.
     (full archives, all stations, harvests, explanations).
  2. A Mesochorio date slice (--start/--end) reproduces the timestamp groups of the full archive
     byte for byte (the IRIs and triples of an observation do not depend on how much is lifted).
  3. The slice from A and from B are isomorphic RDF graphs (rdflib), independent of serialisation.

    python pipeline/check_iri_determinism.py --out kg_build/iri_check
Exit code 0 only if every check passes. Writes a JSON report next to the outputs.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable
SLICE = ("2023-05-28", "2023-06-04")  # contains rain-rate spikes and three E013 cases
GENERATED = "prov:generatedAtTime"
SOURCE_DATE_EPOCH = "1767225600"  # 2026-01-01T00:00:00Z, the same for A and B
RUNS = [  # (name, mapper script, extra args, output files)
    ("mesochorio", "map_mesochorio_to_rdf.py", [], ["mesochorio_mapped_full.ttl", "mesochorio_mapped_full_quality.ttl"]),
    ("mesochorio_slice", "map_mesochorio_to_rdf.py",
     ["--start", SLICE[0], "--end", SLICE[1], "--out", "mesochorio_slice.ttl"], ["mesochorio_slice.ttl", "mesochorio_slice_quality.ttl"]),
    ("roymata_evangelismos", "map_generic_weather.py", [], ["roymata_mapped.ttl", "march_may_mapped.ttl",
                                                        "roymata_mapped_quality.ttl", "march_may_mapped_quality.ttl"]),
    ("papadogiannaki", "map_papadogiannaki_meteo.py", [], ["papadogiannaki_meteo_mapped.ttl", "papadogiannaki_meteo_mapped_quality.ttl"]),
    ("agri", "map_agri_impact.py", [], ["agri_impact_mapped.ttl"]),
    ("xai", "bridge_xai_ontology.py", [], ["xai_explanations_mapped.ttl"]),
]

# Run B: wrap the two input readers so rows arrive shuffled and columns reversed, then run the mapper.
PERTURB = """
import runpy, sys
import pandas as pd
sys.path.insert(0, {here!r})
import station_lifting

def shuffle(df):
    return df.sample(frac=1, random_state=20261105)[list(df.columns)[::-1]].reset_index(drop=True)

orig_load = station_lifting.load_clean_station
station_lifting.load_clean_station = lambda *a, **k: shuffle(orig_load(*a, **k))
# Excel sheets are read by layout (sub-header in row 0, harvest block in fixed columns), so keep
# row 0 and the column order; shuffle only the data rows.
def shuffle_rows(df):
    return pd.concat([df.iloc[:1], df.iloc[1:].sample(frac=1, random_state=20261105)]).reset_index(drop=True)
orig_excel = pd.read_excel
def read_excel(*a, **k):
    out = orig_excel(*a, **k)
    return {{s: shuffle_rows(d) for s, d in out.items()}} if isinstance(out, dict) else shuffle_rows(out)
pd.read_excel = read_excel
sys.argv = [{script!r}] + {args!r}
runpy.run_path({script!r}, run_name="__main__")
"""


def normalised_digest(path: Path) -> tuple[str, int, str]:
    """SHA-256 of the file without generatedAtTime lines, the number of lines dropped, and the SHA-256 of the
    whole file."""
    h, whole, dropped = hashlib.sha256(), hashlib.sha256(), 0
    with open(path, "rb") as f:
        for line in f:
            whole.update(line)
            if GENERATED.encode() in line:
                dropped += 1
                continue
            h.update(line)
    return h.hexdigest(), dropped, whole.hexdigest()


def run_mapper(script: str, args: list[str], out_dir: Path, perturbed: bool) -> float:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd_args = args + ["--out-dir", str(out_dir)]
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="", SOURCE_DATE_EPOCH=SOURCE_DATE_EPOCH)
    if perturbed:
        env.update(TZ="Pacific/Auckland", LC_ALL="C", LANG="C", PYTHONHASHSEED="12345")
        cmd = [PY, "-c", PERTURB.format(here=str(HERE), script=str(HERE / script), args=cmd_args)]
    else:
        env.update(PYTHONHASHSEED="0")
        cmd = [PY, str(HERE / script)] + cmd_args
    t0 = time.time()
    subprocess.run(cmd, cwd=HERE.parent, env=env, check=True, stdout=subprocess.DEVNULL)
    return time.time() - t0


def groups(path: Path, keys: set[str] | None = None) -> list[str]:
    """Timestamp groups (an ex:t_ block plus the observation blocks after it) as text, in file
    order, streamed. With `keys`, only groups whose time key (yyyymmddThhmm) is in it."""
    out: list[str] = []
    cur: list[str] | None = None  # None while still in the header
    keep = False
    block: list[str] = []

    def end_block():
        nonlocal cur, keep
        if not block:
            return
        if block[0].startswith("ex:t_"):
            if cur is not None and keep:
                out.append("".join(cur))
            keep, cur = keys is None or block[0].split()[0][5:] in keys, []
        if cur is not None:
            cur.extend(block + ["\n"])
        block.clear()

    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                block.append(line)
            else:
                end_block()
    end_block()
    if cur is not None and keep:
        out.append("".join(cur))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=HERE.parent / "kg_build" / "iri_check")
    args = parser.parse_args()
    a_dir, b_dir = args.out / "A", args.out / "B"
    report = {"slice": SLICE, "files": {}, "checks": {}}
    ok = True

    for name, script, extra, outputs in RUNS:
        ta = run_mapper(script, extra, a_dir, perturbed=False)
        tb = run_mapper(script, extra, b_dir, perturbed=True)
        for o in outputs:
            (da, na, wa), (db, nb, wb) = normalised_digest(a_dir / o), normalised_digest(b_dir / o)
            same = da == db and wa == wb
            ok &= same
            report["files"][o] = {"identical_whole_file": wa == wb, "sha256_whole_file": wa,
                                  "identical_without_generatedAtTime": da == db, "sha256": da,
                                  "generatedAtTime_lines": na, "bytes": (a_dir / o).stat().st_size,
                                  "seconds_A_B": [round(ta, 1), round(tb, 1)]}
            print(f"[1] {o}: {'identical' if same else 'DIFFERENT'} (A vs B)")

    # 2. slice groups == the same groups in the full archive
    sl = groups(a_dir / "mesochorio_slice.ttl")
    keys = {g.split()[0][5:] for g in sl}
    full = groups(a_dir / "mesochorio_mapped_full.ttl", keys)
    same = sl == full
    ok &= same
    report["checks"]["slice_equals_full_archive_groups"] = {"groups": len(sl), "identical": same}
    print(f"[2] slice vs full archive: {len(sl)} timestamp groups, {'identical' if same else 'DIFFERENT'}")

    # 3. RDF-level: slice A and slice B isomorphic, and their IRI sets equal
    from rdflib import Graph, URIRef
    from rdflib.compare import to_isomorphic
    from rdflib.namespace import PROV
    gs = []
    for d in (a_dir, b_dir):
        g = Graph().parse(d / "mesochorio_slice.ttl", format="turtle")
        g.remove((None, PROV.generatedAtTime, None))
        gs.append(g)
    iris = [{t for tr in g for t in tr if isinstance(t, URIRef)} for g in gs]
    iso = to_isomorphic(gs[0]) == to_isomorphic(gs[1])
    ok &= iso and iris[0] == iris[1]
    report["checks"]["slice_rdf_isomorphic"] = {"triples": len(gs[0]), "iris": len(iris[0]),
                                                "iri_sets_equal": iris[0] == iris[1], "isomorphic": iso}
    print(f"[3] slice A vs B as RDF: {len(gs[0])} triples, {len(iris[0])} IRIs, "
          f"IRI sets {'equal' if iris[0] == iris[1] else 'DIFFERENT'}, {'isomorphic' if iso else 'NOT isomorphic'}")

    report["all_pass"] = bool(ok)
    (args.out / "report.json").write_text(json.dumps(report, indent=1))
    print("ALL PASS" if ok else "FAILURES (see report.json)")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
