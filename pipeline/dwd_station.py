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
4. query:   loads everything into an in-memory Oxigraph store and runs S1, S2, S3, S3b (compared with the pandas
            answers, as in the demo) and D8, D9, D12. D9 and D12 name one reference time and two run IRIs of the
            Crete layers; here they are filled in with the first positive test case and this station's runs.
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


def parametrised(name: str, ref: str, station: str) -> str:
    q = (ROOT / "queries" / name).read_text(encoding="utf-8")
    if name.startswith("D9"):
        q = q.replace('"2023-06-02T21:00:00+03:00"', f'"{ref}"')
    if name.startswith("D12"):
        q = q.replace("/xai/e046-precip-k1-", f"/xai/{station}-precip-k1-")
    return q


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", type=Path, required=True, help="directory for the downloaded DWD zips (new, empty)")
    ap.add_argument("--out", type=Path, required=True, help="directory for the CSV, exports, Turtle and summary")
    ap.add_argument("--no-md5-check", action="store_true")
    a = ap.parse_args(argv)
    import pyoxigraph as ox

    t0 = time.time()
    cfg = load_station_config(CONFIG)
    a.out.mkdir(parents=True, exist_ok=True)
    df = prepare(cfg, fetch(cfg, a.raw, not a.no_md5_check))
    csv = a.out / "dwd_01580_10min.csv"
    df.to_csv(csv, index=False)
    md5 = file_md5(csv)
    if md5 != cfg["source"].get("md5"):
        print(f"prepare: CSV md5 {md5} differs from the configuration ({cfg['source'].get('md5')}); "
              "the products or the pandas parsing changed. Record the new MD5 if the change is intended.")
    source_iri = f"<{cfg['source']['iri']}>"
    st = lift_station_frame(df, a.out / "dwd_01580_station.ttl", STATION_ID, LABEL,
                            f"dwd_01580_10min.csv ({cfg['licence']['attribution']})", md5, source_iri=source_iri,
                            wkt=WKT, altitude_m=ALTITUDE_M, location_note=LOCATION_NOTE, config=cfg)

    codes = [float(c) for c in cfg["missing_values"]]
    model_df = df.copy()
    for c in cfg["variables"]:
        model_df[c] = model_df[c].mask(model_df[c].isin(codes))
    if model_df[list(cfg["variables"])].isna().any().any():
        raise SystemExit("window has partial missing values; the demo feature code assumes complete records")
    test_start = pd.Timestamp(cfg["dwd"]["test_start"])
    ex = rd.exports(model_df, md5, a.out, station=STATION_ID, test_start=test_start, experiment="DWD",
                    script="pipeline/dwd_station.py")
    layers = a.out / "dwd_01580_layers.ttl"
    counts = lift(ex, layers, source=(source_iri, "dwd_01580_10min.csv", md5), config=cfg)
    t_build = time.time() - t0

    store = ox.Store()
    for f in (a.out / "dwd_01580_station.ttl", quality_path(a.out / "dwd_01580_station.ttl"), layers):
        store.load(path=str(f), format=ox.RdfFormat.TURTLE)
    sq, seconds = sc.run_queries(lambda q: sc.sparql_oxigraph(store, q))
    pd_ans = rd.pandas_answers(model_df, [p for p, _ in ex], station=STATION_ID,
                               spike=cfg.get("quality", {}).get("rain_rate_spike"), clock=cfg["time"]["clock"])
    agree = {q: rd.canonical(sq)[q] == rd.canonical(pd_ans)[q] for q in sc.KEYS}

    k1 = next(e for p, e in ex if p.name == f"{STATION_ID}-precip-k1-logistic-combined.json")
    first_pos = next(c["reference_time"] for c in k1["cases"] if c["actual"] == 1)
    # D9 compares STR(?ref); take the literal as the store holds it (Oxigraph writes "+00:00" as "Z")
    iri = f"{DATA_BASE}{STATION_ID}/t_{pd.Timestamp(first_pos):%Y%m%dT%H%M}"
    ref = sc.sparql_oxigraph(store, "PREFIX time: <http://www.w3.org/2006/time#> SELECT ?v WHERE "
                             f"{{ <{iri}> time:inXSDDateTimeStamp ?v }}")[0]["v"]
    d_rows = {}
    for key, name in [("D8", "D8_quality.rq"), ("D9", "D9_inputs_with_time_and_unit.rq"),
                      ("D12", "D12_model_disagreement.rq")]:
        t = time.time()
        d_rows[key] = len(sc.sparql_oxigraph(store, parametrised(name, ref, STATION_ID)))
        seconds[key] = round(time.time() - t, 2)
        print(f"  SPARQL {key}: {d_rows[key]} rows [{seconds[key]} s]")

    summary = {"station": STATION_ID, "window": cfg["dwd"]["window"], "test_start": str(test_start),
               "data_md5": md5, "records": int(len(df)), "station_counts": st, "layer_counts": counts,
               "triples": len(store), "S_rows": {q: len(sq[q]) for q in sc.KEYS},
               "S_sparql_equals_pandas": agree, "D_rows": d_rows, "D9_reference_time": ref,
               "positives_test": {p.name: sum(c["actual"] for c in e["cases"]) for p, e in ex},
               "seconds": {"build": round(t_build, 1), "queries": seconds, "total": round(time.time() - t0, 1)}}
    (a.out / "dwd_summary.json").write_text(json.dumps(summary, indent=1, default=str) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1, default=str))
    return 0 if all(agree.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
