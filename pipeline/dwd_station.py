"""Open-station instance: one DWD 10-minute station through the whole pipeline. Everything station-specific is in pipeline/stations/dwd_01580.json; the lifter and the bridge get
that configuration and contain no DWD-specific code.

    python pipeline/dwd_station.py --raw /tmp/dwd_raw_new --out kg_build/dwd

1. fetch:   downloads the configured product zips from opendata.dwd.de into --raw (a new, empty directory; nothing
            from it is executed) and checks their MD5s against the configuration. The raw files are not
            redistributed by TwinODIS; this script is how others get them.
2. prepare: reads the product files straight from the zips, joins them on MESS_DATUM, keeps the configured window,
            maps the columns (dwd.columns: source column, optional scale; missing-value codes stay codes so the
            lifter's configured missing_values handles them) and drops records where every product reports no value
            (a gap, as an absent Davis record). Writes <out>/dwd_01580_10min.csv.
3. lift:    station_lifting.lift_station_frame with the configuration; logistic + XGBoost "rain in the label
            record" at horizons 1 and 6 with the synthetic demo's features and exporter (demo/run_demo.exports);
            bridge_attributions.lift with the configuration.
4. query:   loads everything into an in-memory Oxigraph store and runs S1, S2, S3, S3b and D7-D12b, each compared
            with an answer computed in pandas from the frame and the exports. D9/D10 name one Crete reference time and
            D12/D12b two Crete run IRIs; here they are filled in with the first positive test case and this station's runs.
            Writes <out>/dwd_summary.json. SHACL: pipeline/validate_kg.py on the three Turtle files.

Licence of the data: CC BY 4.0, attribution string in the configuration ("licence").
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
sys.path.insert(0, str(ROOT / "demo"))
from station_lifting import DATA_BASE, file_md5, lift_station_frame, load_station_config, quality_path  # noqa: E402
from bridge_attributions import lift  # noqa: E402
import signature_cqs as sc  # noqa: E402
import run_demo as rd  # noqa: E402

CONFIG = ROOT / "pipeline" / "stations" / "dwd_01580.json"
STATION_ID = "dwd-01580"
LABEL = "DWD station 01580 Geisenheim"
WKT = "POINT(7.9548 49.9859)"
ALTITUDE_M = 111.15
LOCATION_NOTE = "Coordinates and altitude from DWD Metadaten_Geographie_01580.txt (valid since 2006-12-01)."


def fetch(cfg: dict, raw: Path, check_md5: bool = True) -> list[Path]:
    raw.mkdir(parents=True, exist_ok=True)
    paths = []
    for rel, md5 in cfg["dwd"]["products"].items():
        p = raw / Path(rel).name
        if not p.exists():
            with urllib.request.urlopen(cfg["dwd"]["base_url"] + rel, timeout=120) as r:
                p.write_bytes(r.read())
        got = hashlib.md5(p.read_bytes()).hexdigest()
        print(f"fetch: {p.name} md5 {got}" + ("" if got == md5 else f" (configuration: {md5})"))
        if check_md5 and got != md5:
            raise SystemExit(f"{p.name}: MD5 differs from the configuration; DWD may have reissued the file. "
                             "Re-run with --no-md5-check and record the new MD5.")
        paths.append(p)
    return paths


def read_product(zpath: Path) -> pd.DataFrame:
    with zipfile.ZipFile(zpath) as z:
        name = next(n for n in z.namelist() if n.startswith("produkt_") and n.endswith(".txt"))
        df = pd.read_csv(io.BytesIO(z.read(name)), sep=";", skipinitialspace=True, dtype={"MESS_DATUM": str})
    df["timestamp"] = pd.to_datetime(df["MESS_DATUM"], format="%Y%m%d%H%M")
    return df.drop(columns=["STATIONS_ID", "MESS_DATUM", "QN", "eor"], errors="ignore").set_index("timestamp")


def prepare(cfg: dict, zips: list[Path]) -> pd.DataFrame:
    raw = pd.concat([read_product(z) for z in zips], axis=1, join="outer")
    lo, hi = (pd.Timestamp(t) for t in cfg["dwd"]["window"])
    raw = raw.loc[lo:hi]
    codes = [float(c) for c in cfg["missing_values"]]
    cols = cfg["dwd"]["columns"]
    used = sorted({c["from"] for c in cols.values()})
    gap = raw[used].isin(codes).all(axis=1) | raw[used].isna().all(axis=1)
    raw = raw[~gap]
    out = pd.DataFrame({"timestamp": raw.index})
    for col, spec in cols.items():
        v = raw[spec["from"]].to_numpy(float)
        keep = np.isin(v, codes) | np.isnan(v)
        out[col] = np.where(keep, v, np.round(v * spec.get("scale", 1), 3))
    print(f"prepare: {len(out)} records {lo} .. {hi}, {int(gap.sum())} all-missing records dropped as gaps, "
          f"missing codes kept per column: {dict((c, int(np.isin(out[c], codes).sum())) for c in cols)}")
    return out.reset_index(drop=True)


def parametrised(name: str, ref: str, station: str, instant: str) -> str:
    """D9 and D10 name one Crete reference time, D12/D12b two Crete run IRIs: fill in this station's."""
    q = (ROOT / "queries" / name).read_text(encoding="utf-8")
    if name.startswith("D9"):
        q = q.replace('"2023-06-02T21:00:00+03:00"', f'"{ref}"')
    if name.startswith("D10"):
        q = q.replace("<https://w3id.org/twinodis/data/mesochorio/t_20230602T2050>", f"<{instant}>")
    if name.startswith("D12"):
        q = q.replace("/xai/e046-precip-k1-", f"/xai/{station}-precip-k1-")
    return q


D_QUERIES = ["D7_provenance.rq", "D8_quality.rq", "D9_inputs_with_time_and_unit.rq", "D10_derived_values.rq",
             "D11_station_locations.rq", "D12_model_disagreement.rq", "D12b_shared_variable.rq"]


def d_pandas(cfg: dict, model_df: pd.DataFrame, ex: list, pd_ans: dict, first_pos: pd.Timestamp) -> dict:
    """Expected row counts of D7-D12b, computed from the frame and the exports, not from the RDF.
    An observation exists in the station graph iff its value is not NaN in model_df (codes and implausible
    values masked); xai:refersToObservation links regardless, so D8/D9/D10 count only existing ones."""
    have = {(c, t.to_pydatetime()) for c in cfg["variables"] for t in model_df.loc[model_df[c].notna(), "timestamp"]}
    flagged = pd_ans["_flagged"]
    out = {"D7": sum(len(e["cases"]) for _, e in ex), "D8": 0, "D9": 0}
    for _, e in ex:
        for c in e["cases"]:
            at_ref = pd.Timestamp(c["reference_time"]) == first_pos
            for a in c["attributions"]:
                obs = {(s["column"], sc.parse(s["time"])) for s in a["sources"]} & have
                out["D8"] += len(obs & flagged)
                # the bridge writes xai:hasLag (lag 0 included) for a single-source feature
                lag = len(a["sources"]) == 1 and a["sources"][0].get("lag_records") is not None
                if at_ref and lag:
                    out["D9"] += len(obs)
    row = model_df.loc[model_df["timestamp"] == first_pos].iloc[0]
    out["D10"] = sum(int(pd.notna(row[s])) for v, srcs in cfg["derived_from"].items() if pd.notna(row[v])
                     for s in srcs)
    out["D11"] = 1  # one station, one sensor node (station_lifting: sosa:hosts ex:sensor)
    L, X = pd_ans["_runs"][(1, "logistic")], pd_ans["_runs"][(1, "xgboost")]
    out["D12"] = sum(len(L["tops"][r]) * len(X["tops"][r]) for r in set(L["tops"]) & set(X["tops"]))
    out["D12b"] = sc.d12("k1", L, X)[0]["sharedVariable"]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", type=Path, required=True, help="directory for the downloaded DWD zips (new, empty)")
    ap.add_argument("--out", type=Path, required=True, help="directory for the CSV, exports, Turtle and summary")
    ap.add_argument("--no-md5-check", action="store_true")
    a = ap.parse_args(argv)
    import pyoxigraph as ox

    t0 = time.time()
    step = {}

    def lap(name: str, since: float) -> float:
        now = time.time()
        step[name] = round(now - since, 1)
        print(f"[{name}: {step[name]} s]", flush=True)
        return now

    cfg = load_station_config(CONFIG)
    a.out.mkdir(parents=True, exist_ok=True)
    zips = fetch(cfg, a.raw, not a.no_md5_check)
    t = lap("fetch", t0)
    df = prepare(cfg, zips)
    csv = a.out / "dwd_01580_10min.csv"
    df.to_csv(csv, index=False)
    md5 = file_md5(csv)
    if md5 != cfg["source"].get("md5"):
        print(f"prepare: CSV md5 {md5} differs from the configuration ({cfg['source'].get('md5')}); "
              "the products or the pandas parsing changed. Record the new MD5 if the change is intended.")
    t = lap("prepare", t)
    source_iri = f"<{cfg['source']['iri']}>"
    st = lift_station_frame(df, a.out / "dwd_01580_station.ttl", STATION_ID, LABEL,
                            f"dwd_01580_10min.csv ({cfg['licence']['attribution']})", md5, source_iri=source_iri,
                            wkt=WKT, altitude_m=ALTITUDE_M, location_note=LOCATION_NOTE, config=cfg)
    t = lap("lift_station", t)

    # the frame the models see: missing codes and implausible values as NaN, as the lifter leaves them out;
    # a case whose features or label touch a missing value is dropped (demo/run_demo.frame)
    codes = [float(c) for c in cfg["missing_values"]]
    model_df = df.copy()
    for c in cfg["variables"]:
        lo, hi = cfg["plausible"].get(c, (None, None))
        bad = model_df[c].isin(codes)
        if lo is not None:
            bad |= model_df[c] < lo
        if hi is not None:
            bad |= model_df[c] > hi
        model_df[c] = model_df[c].mask(bad)
    missing = {c: int(model_df[c].isna().sum()) for c in cfg["variables"]}
    print(f"model frame: {len(model_df)} records, missing per column {missing}")
    test_start = pd.Timestamp(cfg["dwd"]["test_start"])
    ex = rd.exports(model_df, md5, a.out, station=STATION_ID, test_start=test_start, experiment="DWD",
                    script="pipeline/dwd_station.py")
    t = lap("fit_export", t)
    layers = a.out / "dwd_01580_layers.ttl"
    counts = lift(ex, layers, source=(source_iri, "dwd_01580_10min.csv", md5), config=cfg)
    t = lap("bridge", t)
    t_build = t - t0

    store = ox.Store()
    for f in (a.out / "dwd_01580_station.ttl", quality_path(a.out / "dwd_01580_station.ttl"), layers):
        store.load(path=str(f), format=ox.RdfFormat.TURTLE)
    t = lap("load_store", t)
    sq, seconds = sc.run_queries(lambda q: sc.sparql_oxigraph(store, q))
    t = lap("S_queries", t)
    after_outage = bool(cfg.get("quality", {}).get("after_outage"))
    pd_ans = rd.pandas_answers(model_df, [p for p, _ in ex], station=STATION_ID,
                               spike=cfg.get("quality", {}).get("rain_rate_spike"), clock=cfg["time"]["clock"],
                               after_outage=after_outage)
    agree = {q: rd.canonical(sq)[q] == rd.canonical(pd_ans)[q] for q in sc.KEYS}
    t = lap("pandas_S", t)

    k1 = next(e for p, e in ex if p.name == f"{STATION_ID}-precip-k1-logistic-combined.json")
    first_pos = next(c["reference_time"] for c in k1["cases"] if c["actual"] == 1)
    # D9 compares STR(?ref); take the literal as the store holds it (Oxigraph writes "+00:00" as "Z")
    iri = f"{DATA_BASE}{STATION_ID}/t_{pd.Timestamp(first_pos):%Y%m%dT%H%M}"
    ref = sc.sparql_oxigraph(store, "PREFIX time: <http://www.w3.org/2006/time#> SELECT ?v WHERE "
                             f"{{ <{iri}> time:inXSDDateTimeStamp ?v }}")[0]["v"]
    d_rows, d_answers = {}, {}
    for name in D_QUERIES:
        key = name.split("_")[0]
        tq = time.time()
        rows = sc.sparql_oxigraph(store, parametrised(name, ref, STATION_ID, iri))
        seconds[key] = round(time.time() - tq, 2)
        d_rows[key] = (int(rows[0]["eventsSharingAVariable"]) if key == "D12b" else len(rows))
        if key in ("D10", "D11") or (key == "D8" and len(rows) <= 20):
            d_answers[key] = rows
        print(f"  SPARQL {key}: {d_rows[key]} [{seconds[key]} s]", flush=True)
    t = lap("D_queries", t)
    d_expected = d_pandas(cfg, model_df, ex, pd_ans, pd.Timestamp(first_pos))
    d_agree = {q: d_rows[q] == d_expected[q] for q in d_rows}
    t = lap("pandas_D", t)

    per_run = {p.name: {"N": len(e["cases"]), "positives": sum(c["actual"] for c in e["cases"])} for p, e in ex}
    summary = {"station": STATION_ID, "window": cfg["dwd"]["window"], "test_start": str(test_start),
               "data_md5": md5, "records": int(len(df)), "model_frame_missing": missing,
               "station_counts": st, "layer_counts": counts,
               "triples": len(store), "flagged_readings_pandas": len(pd_ans["_flagged"]),
               "S_rows": {q: len(sq[q]) for q in sc.KEYS}, "S_answers": rd.canonical(sq),
               "S_sparql_equals_pandas": agree, "D_rows": d_rows, "D_expected_pandas": d_expected,
               "D_sparql_equals_pandas": d_agree, "D_answers": d_answers,
               "D9_D10_reference_time": ref, "test_cases": per_run,
               "seconds": {"steps": step, "build": round(t_build, 1), "queries": seconds,
                           "total": round(time.time() - t0, 1)}}
    (a.out / "dwd_summary.json").write_text(json.dumps(summary, indent=1, default=str) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("S_answers", "D_answers")}, indent=1, default=str))
    return 0 if all(agree.values()) and all(d_agree.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
