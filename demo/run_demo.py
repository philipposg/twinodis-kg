"""Synthetic demo fixture: the whole pipeline end to end on generated data, in well under a minute on CPU.

    python demo/run_demo.py            # check against demo/expected_answers.json
    python demo/run_demo.py --keep out/ # also keep the CSV, exports and Turtle

What it does:
1. Generates a station series for a fictitious station "demo" (seeded; values come from simple random processes, nothing
   is fitted to or copied from any real station, so everything here may be published). 10-minute records from
   2023-03-13 to 2023-03-29, containing
   - the spring DST jump (01:50 -> 03:00 local on 2023-03-26, as the Davis loggers record it),
   - logging gaps (one of 2 h 40 min, two single missing records),
   - a rain-rate spike (1234.5 mm/h) inside a forced rain event: above 500 mm/h it gets a dqv:QualityAnnotation, and
     above 900 mm/h it is masked (set to missing) before fitting, like the planned rain_ceiling step.
2. Builds features of every kind the exporter knows: plain and lagged readings, derived ones (recent_rain_flag,
   humidity_tendency), calendar ones (hour_sin, hour_cos; no source), and fits both models (logistic regression,
   XGBoost) for "rain in the label record" at horizons 1 and 6.
3. Writes mfao-attributions/1 exports with the exporter's own attribution code (pipeline/export_attributions.py:
   contributions, sources_of), lifts the station with station_lifting.lift_station_frame and the exports with
   bridge_attributions.lift, loads everything into an in-memory Oxigraph store and runs the signature CQs S1, S2, S3,
   S3b (queries/).
4. Computes the same answers independently in Python (signature_cqs.per_run / d12) and compares three ways:
   SPARQL = pandas, and both = demo/expected_answers.json. Exit status 0 only if all agree.

--write-expected regenerates demo/expected_answers.json (review the diff before committing it).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "pipeline"))
from station_lifting import DATA_BASE, DERIVED_FROM, file_md5, lift_station_frame, quality_path  # noqa: E402
from bridge_attributions import check, lift  # noqa: E402
from export_attributions import LABEL_RULE, contributions, sources_of  # noqa: E402
import signature_cqs as sc  # noqa: E402

SEED = 20261120
STATION = "demo"
EXPECTED = HERE / "expected_answers.json"
START, END = "2023-03-13 00:00", "2023-03-29 23:50"
TEST_START = pd.Timestamp("2023-03-24 00:00")
DST_GAP = (pd.Timestamp("2023-03-26 01:50"), pd.Timestamp("2023-03-26 03:00"))  # local times strictly between: none
GAPS = [("2023-03-27 09:10", "2023-03-27 11:40"), ("2023-03-25 15:30", "2023-03-25 15:30"),
        ("2023-03-28 04:20", "2023-03-28 04:20")]
RAIN_EVENT = ("2023-03-25 05:40", "2023-03-25 07:10")  # forced wet spell in the test period
SPIKE_AT, SPIKE_RATE = pd.Timestamp("2023-03-25 06:20"), 1234.5
CEILING = 900  # mm/h: rain_rate at or above is masked before fitting
MASK_REASON = f"rain_ceiling: rain_rate >= {CEILING} mm/h set to missing before fitting"
HORIZONS = (1, 6)
FEATURES = ["out_hum", "bar", "rain", "temp_out_lag1", "wind_speed_lag2", "rain_rate_lag1",
            "recent_rain_flag", "humidity_tendency", "hour_sin", "hour_cos"]
COLUMNS = ["temp_out", "out_hum", "rain", "rain_rate", "dew_pt", "bar", "wind_speed"]


# ---------------------------------------------------------------- 1. synthetic station series

def ar1(rng, n: int, phi: float, sigma: float) -> np.ndarray:
    x = np.zeros(n)
    e = rng.normal(0, sigma, n)
    for i in range(1, n):
        x[i] = phi * x[i - 1] + e[i]
    return x


def generate() -> pd.DataFrame:
    rng = np.random.default_rng(SEED)
    t = pd.date_range(START, END, freq="10min")
    t = t[~((t > DST_GAP[0]) & (t < DST_GAP[1]))]  # the logger clock jumps an hour; elapsed time stays 10 min
    for a, b in GAPS:
        t = t[~((t >= pd.Timestamp(a)) & (t <= pd.Timestamp(b)))]
    n = len(t)
    hour = t.hour.to_numpy() + t.minute.to_numpy() / 60

    # wet/dry two-state chain; rain falls in 0.2 mm bucket tips
    wet = np.zeros(n, dtype=bool)
    for i in range(1, n):
        wet[i] = rng.random() < (0.88 if wet[i - 1] else 0.015)
    forced = (t >= pd.Timestamp(RAIN_EVENT[0])) & (t <= pd.Timestamp(RAIN_EVENT[1]))
    wet |= forced
    tips = np.where(wet, rng.poisson(1.6, n), 0)
    tips[forced & (tips == 0)] = 1
    rain = 0.2 * tips
    rain_rate = np.round(np.where(tips > 0, rain * 6 * rng.uniform(1.0, 3.0, n), 0.0), 1)
    rain_rate[t == SPIKE_AT] = SPIKE_RATE

    wet_memory = pd.Series(wet.astype(float)).ewm(halflife=12).mean().to_numpy()
    temp = 14 + 5 * np.sin(2 * np.pi * (hour - 9) / 24) - 3 * wet_memory + ar1(rng, n, 0.97, 0.25)
    hum = np.clip(62 - 1.5 * (temp - 14) + 30 * wet_memory + ar1(rng, n, 0.95, 1.2), 15, 100)
    bar = 1013 + np.cumsum(rng.normal(0, 0.08, n)) - 4 * wet_memory
    wind = 1.6 * np.round(np.abs(6 + 8 * wet_memory + ar1(rng, n, 0.9, 1.5)) / 1.6)  # 1.6 km/h logging grid
    a, b = 17.62, 243.12  # Magnus dew point, as a console computes it
    g = np.log(hum / 100) + a * temp / (b + temp)
    dew = b * g / (a - g)
    return pd.DataFrame({"timestamp": t, "temp_out": np.round(temp, 1), "out_hum": np.round(hum).astype(float),
                         "rain": np.round(rain, 1), "rain_rate": rain_rate, "dew_pt": np.round(dew, 1),
                         "bar": np.round(bar, 1), "wind_speed": np.round(wind, 1)})


# ---------------------------------------------------------------- 2. features, labels, models

def frame(df: pd.DataFrame, k: int) -> pd.DataFrame:
    """Row lags (records back, so a lag after a gap is older than nominal), the label as the harness picks it."""
    d = df.copy()
    masked = d["rain_rate"] >= CEILING
    d["rain_rate_m"] = d["rain_rate"].mask(masked)
    d["masked_rr"] = masked
    for col, lag in [("temp_out", 1), ("wind_speed", 2), ("out_hum", 1)]:
        d[f"{col}_lag{lag}"] = d[col].shift(lag)
    d["rain_rate_lag1"] = d["rain_rate_m"].shift(1)
    d["masked_rr_lag1"] = d["masked_rr"].shift(1, fill_value=False)
    d["recent_rain_flag"] = (d["rain_rate_lag1"] > 0).astype(float)
    d["humidity_tendency"] = d["out_hum"] - d["out_hum_lag1"]
    hour = d["timestamp"].dt.hour + d["timestamp"].dt.minute / 60
    d["hour_sin"], d["hour_cos"] = np.sin(2 * np.pi * hour / 24), np.cos(2 * np.pi * hour / 24)
    d["target_time"] = d["timestamp"] + pd.Timedelta(minutes=10 * k)
    lab = df[["timestamp", "rain"]].rename(columns={"timestamp": "valid_time", "rain": "rain_at_label"})
    d = pd.merge_asof(d.sort_values("target_time"), lab, left_on="target_time", right_on="valid_time",
                      direction="forward", tolerance=pd.Timedelta(minutes=10)).sort_values("timestamp")
    d = d.dropna(subset=["valid_time", "rain_at_label"] + [f for f in FEATURES if f != "rain_rate_lag1"])
    # rain_rate_lag1 may be absent only where the ceiling masked it; a reading the station did not report drops the case
    d = d[d["rain_rate_lag1"].notna() | d["masked_rr_lag1"]].reset_index(drop=True)
    d["y_event"] = (d["rain_at_label"] > 0).astype(int)
    return d


def fit(name: str, X: np.ndarray, y: np.ndarray):
    if name == "logistic":
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
        return make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000)).fit(X, y)
    import xgboost as xgb
    return xgb.XGBClassifier(n_estimators=40, max_depth=3, learning_rate=0.2, n_jobs=2, random_state=SEED,
                             tree_method="hist").fit(X, y)


def exports(df: pd.DataFrame, data_md5: str, out: Path, station: str = STATION, test_start: pd.Timestamp = TEST_START,
            experiment: str = "DEMO", script: str = "demo/run_demo.py") -> list[tuple[Path, dict]]:
    """Run ids are <station>-precip-k<k>-<model>-combined; pipeline/dwd_station.py reuses this for a real station."""
    times = set(df["timestamp"])
    stamps = list(df["timestamp"])
    pos = {t: i for i, t in enumerate(stamps)}
    result = []
    for k in HORIZONS:
        d = frame(df, k)
        tr, te = d[d["timestamp"] < test_start], d[d["timestamp"] >= test_start].reset_index(drop=True)
        fill = tr["rain_rate_lag1"].median()  # logistic: impute the masked input with the training median
        for model in ("logistic", "xgboost"):
            Xtr, Xte = tr[FEATURES].to_numpy(float), te[FEATURES].to_numpy(float)
            if model == "logistic":
                j = FEATURES.index("rain_rate_lag1")
                Xtr[np.isnan(Xtr[:, j]), j] = fill
                Xte[np.isnan(Xte[:, j]), j] = fill
            m = fit(model, Xtr, tr["y_event"].to_numpy())
            c, base, logit, gap, method = contributions(model, m, Xte)
            cases = []
            for i, row in te.iterrows():
                ref = row["timestamp"]
                atts = []
                for jf, f in enumerate(FEATURES):
                    srcs = []
                    for col, lag in sources_of(f, []):
                        t_src = stamps[pos[ref] - lag]
                        s = {"column": col, "time": str(t_src), "lag_records": lag}
                        if col == "rain_rate" and lag == 1 and row["masked_rr_lag1"]:
                            s["masked"] = MASK_REASON
                        srcs.append(s)
                    atts.append({"feature": f, "contribution": round(float(c[i, jf]), 9), "sources": srcs})
                margin = float(base[i] + c[i].sum())
                # 9 decimals, as pipeline/export_attributions.py writes them (see bridge_attributions.dec)
                cases.append({"reference_time": str(ref), "valid_time": str(row["valid_time"]),
                              "score": round(1 / (1 + math.exp(-margin)), 9), "predicted": int(margin >= 0),
                              "actual": int(row["y_event"]), "base_value": round(float(base[i]), 9),
                              "margin": round(float(logit[i]), 9), "selection": "all",
                              "attributions": atts})
            assert all(pd.Timestamp(s["time"]) in times for cs in cases for a in cs["attributions"] for s in a["sources"])
            run_id = f"{station}-precip-k{k}-{model}-combined"
            ex = {"format": "mfao-attributions/1",
                  "run": {"id": run_id, "station": station, "experiment": experiment, "model": model, "task": "precip",
                          "horizon_steps": k, "feature_set": "combined", "info_set": station,
                          "script": script, "data_md5": data_md5, "label_rule": LABEL_RULE,
                          "train": f"before {test_start}", "test": f"from {test_start}",
                          "additivity_max_gap": gap},
                  "method": method, "cases": cases}
            p = out / f"{run_id}.json"
            p.write_text(json.dumps(ex, sort_keys=True, separators=(",", ":")), encoding="utf-8")
            check(ex, p)
            result.append((p, ex))
    return result


# ---------------------------------------------------------------- 3./4. lift, query, compare

def after_outage_flags(df: pd.DataFrame, columns, step: pd.Timedelta = pd.Timedelta(minutes=10)) -> set:
    """(column, time) of each reading whose slot one step earlier is absent or has no value for that column
    (the station configuration's quality.after_outage rule, computed here from the frame, not from the RDF).
    The first record has no earlier slot and is not flagged. `df`: missing values already NaN."""
    full = df.set_index("timestamp")
    out = set()
    for col in columns:
        present = full[col].dropna().index
        have = set(present)
        out |= {(col, t.to_pydatetime()) for t in present if t != full.index[0] and (t - step) not in have}
    return out


def pandas_answers(df: pd.DataFrame, paths: list[Path], station: str = STATION, spike: float | None = sc.SPIKE,
                   clock: str = "local-eu-dst", after_outage: bool = False) -> dict:
    """spike: the station configuration's rain-rate quality threshold (None: the station has no such rule);
    clock: its time.clock (S1 ages are elapsed UTC minutes); after_outage: the configuration's post-outage rule
    (df then holds NaN for missing and implausible values)."""
    times = [t.to_pydatetime() for t in df["timestamp"]]
    position = {t: i for i, t in enumerate(times)}
    flagged = (set() if spike is None else
               {("rain_rate", t.to_pydatetime()) for t in df.loc[df["rain_rate"] > spike, "timestamp"]})
    if after_outage:
        flagged |= after_outage_flags(df, [c for c in df.columns if c != "timestamp"])
    out = {"S1": [], "S2": [], "S3": [], "S3b": [], "_flagged": flagged, "_runs": {}}
    for k in HORIZONS:
        res = {}
        for model in ("logistic", "xgboost"):
            p = next(p for p in paths if p.name == f"{station}-precip-k{k}-{model}-combined.json")
            res[model] = sc.per_run(sc.load_export(p), times, position, flagged, clock)
            out["_runs"][(k, model)] = res[model]
            out["S1"].append(res[model]["s1"])
            out["S2"] += res[model]["s2"]
            out["S3b"] += res[model]["s3b"]
        out["S3"].append(sc.d12(f"{station}-precip-k{k}-combined", res["logistic"], res["xgboost"])[0])
    return out


def canonical(ans: dict) -> dict:
    """Rows sorted by their keys, numbers as int, so answers from either side compare and diff cleanly."""
    return {q: sorted(([{c: (int(v) if isinstance(v, (int, Decimal)) else v) for c, v in r.items()} for r in ans[q]]),
                      key=lambda r: tuple(str(r[k]) for k in sc.KEYS[q])) for q in sc.KEYS}


def run(work: Path) -> dict:
    import pyoxigraph as ox
    t0 = time.time()
    df = generate()
    csv = work / "demo_station.csv"
    df.to_csv(csv, index=False)
    md5 = file_md5(csv)
    source_iri = f"<{DATA_BASE}source/demo_station.csv>"
    station_ttl = work / "demo_station.ttl"
    st = lift_station_frame(df, station_ttl, STATION, "Synthetic demo station",
                            "demo_station.csv (synthetic series written by demo/run_demo.py, seed %d)" % SEED, md5,
                            source_iri=source_iri)
    ex = exports(df, md5, work)
    layers = work / "demo_layers.ttl"
    counts = lift(ex, layers, source=(source_iri, "demo_station.csv", md5))
    t_build = time.time() - t0

    store = ox.Store()
    for f in (station_ttl, quality_path(station_ttl), layers):
        store.load(path=str(f), format=ox.RdfFormat.TURTLE)
    sq, seconds = sc.run_queries(lambda q: sc.sparql_oxigraph(store, q))
    pd_ans = pandas_answers(df, [p for p, _ in ex])
    # D1-D6b as published name one Mesochorio reference time, instant and run pair; fill in the demo's, as
    # pipeline/dwd_station.py does for DWD, and compare the row counts with counts computed from the frame and exports.
    k1 = next(e for p, e in ex if p.name == f"{STATION}-precip-k1-logistic-combined.json")
    first_pos = next(c["reference_time"] for c in k1["cases"] if c["actual"] == 1)
    iri = f"{DATA_BASE}{STATION}/t_{pd.Timestamp(first_pos):%Y%m%dT%H%M}"
    ref = sc.sparql_oxigraph(store, "PREFIX time: <http://www.w3.org/2006/time#> SELECT ?v WHERE "
                             f"{{ <{iri}> time:inXSDDateTimeStamp ?v }}")[0]["v"]
    d_sparql = {}
    for name in sc.D_QUERIES:
        key = name.split("_")[0]
        rows = sc.sparql_oxigraph(store, sc.parametrised(name, ref, STATION, iri))
        d_sparql[key] = int(rows[0]["eventsSharingAVariable"]) if key == "D6b" else len(rows)
    d_pandas = sc.d_pandas({"variables": COLUMNS, "derived_from": DERIVED_FROM}, df, ex, pd_ans,
                           pd.Timestamp(first_pos))
    facts = {"records": int(len(df)), "observations": st["observations"], "quality_annotations": st["quality_annotations"],
             "masked_sources": sum(1 for _, e in ex for c in e["cases"] for a in c["attributions"]
                                   for s in a["sources"] if s.get("masked")),
             "triples": len(store), **{k: v for k, v in counts.items()}}
    return {"facts": facts, "sparql": {**canonical(sq), "D_rows": d_sparql},
            "pandas": {**canonical(pd_ans), "D_rows": d_pandas},
            "seconds": {"build": round(t_build, 1), "queries": seconds, "total": round(time.time() - t0, 1)}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keep", type=Path, help="write the CSV, exports and Turtle here instead of a temporary directory")
    ap.add_argument("--write-expected", action="store_true", help=f"(re)write {EXPECTED.relative_to(ROOT)}")
    a = ap.parse_args(argv)
    if a.keep:
        a.keep.mkdir(parents=True, exist_ok=True)
        r = run(a.keep)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            r = run(Path(tmp))
    print("facts:", json.dumps(r["facts"]))
    print("seconds:", json.dumps(r["seconds"]))
    if a.write_expected:
        if r["sparql"] != r["pandas"]:
            print("SPARQL and pandas disagree; not writing the expected answers")
            return 1
        EXPECTED.write_text(json.dumps({"facts": r["facts"], "answers": r["sparql"]}, indent=1) + "\n", encoding="utf-8")
        print(f"written {EXPECTED}")
        return 0
    exp = json.loads(EXPECTED.read_text(encoding="utf-8"))
    checks = {"SPARQL = pandas": r["sparql"] == r["pandas"], "SPARQL = expected": r["sparql"] == exp["answers"],
              "pandas = expected": r["pandas"] == exp["answers"], "facts = expected": r["facts"] == exp["facts"]}
    for name, ok in checks.items():
        print(f"{name}: {'OK' if ok else 'DIFFERS'}")
    if not all(checks.values()):
        for q in [*sc.KEYS, "D_rows"]:
            for side in ("sparql", "pandas"):
                if r[side][q] != exp["answers"][q]:
                    print(f"  {q} {side}: {json.dumps(r[side][q])}\n  {q} expected: {json.dumps(exp['answers'][q])}")
        if r["facts"] != exp["facts"]:
            print(f"  facts: {json.dumps(r['facts'])}\n  expected: {json.dumps(exp['facts'])}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
