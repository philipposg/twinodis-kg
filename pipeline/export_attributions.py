"""Export per-prediction attributions of a strict-harness run in twinodis-attributions/1.

The command-line run needs the TwinODIS forecasting harness and the station data, neither of which
is part of this release; the attribution code (contributions, sources_of) is used by demo/run_demo.py
on its own. The command-line run
  1. extracts the harness (exp_harness.py + the helpers it imports) from a pinned commit of the
     analysis repository into a gitignored folder and imports them from there;
  2. reproduces one E046 configuration (strict information set, chronological hold-out
     train < 2022 / test >= 2023, logistic regression) and stops unless the reproduced AP equals
     the AP in the run's metrics file (to 1e-6);
  3. computes exact logit contributions for EVERY test-set reference time and EVERY feature
     (standardised value x coefficient; intercept + contributions = decision function, checked), and
  4. writes them with, per attribution, the timestamps of the station records the feature value is
     computed from. No raw values are written.

    python pipeline/export_attributions.py --task precip --horizon 1 --models logistic,xgboost --cases all \
        --out-dir kg_build/exports
    python pipeline/export_attributions.py --task wind --horizon 6 --models logistic,xgboost --cases sample \
        --out-dir kg_build/exports
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
HARNESS_BRANCH = "origin/xai-continuation"
HARNESS_FILES = ["scripts/exp_harness.py", "scripts/weather_exp_utils.py", "scripts/xai_quality_utils.py"]
METRICS = "outputs/experiments/e046_multi_horizon.json"
FMT = "%Y-%m-%d %H:%M:%S"

# Source columns and record lags of each feature (add_structured_rain_features in
# xai_quality_utils.py and build_feature_frame in weather_exp_utils.py at the pinned commit).
# A plain column is read at the reference record (lag 0); "<col>_lag<k>" at the k-th previous record.
DERIVED_SOURCES = {
    "recent_rain_flag": [("rain_rate", 1)],
    "rain_memory_sum": [("rain_rate", 1), ("rain_rate", 2), ("rain_rate", 3)],
    "pressure_tendency": [("bar", 0), ("bar", 1)],
    "humidity_tendency": [("out_hum", 0), ("out_hum", 1)],
    "wind_tendency": [("wind_speed", 0), ("wind_speed", 1)],
    "dewpoint_tendency": [("dew_pt", 0), ("dew_pt", 1)],
    "humid_pressure_interaction": [("out_hum", 0), ("bar", 0)],
    "moisture_rain_interaction": [("out_hum", 0), ("rain_rate", 1)],
}
NO_SOURCE = {"hour_sin", "hour_cos", "month_sin", "month_cos"}  # calendar features
STATION_COLUMNS = {"temp_out", "out_hum", "rain", "rain_rate", "dew_pt", "bar", "wind_speed"}


# exp_harness.build_frame: merge_asof(direction="forward", tolerance=10 min) on naive local times
LABEL_RULE = ("label = first record at or after t + 10k min (naive local logger time), at most 10 min later; "
              "rows without such a record are dropped")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=True).stdout


def extract_harness(commit: str) -> Path:
    dest = REPO / "kg_build" / "xai_harness" / commit
    dest.mkdir(parents=True, exist_ok=True)
    for f in HARNESS_FILES + [METRICS]:
        (dest / Path(f).name).write_text(git("show", f"{commit}:{f}"), encoding="utf-8")
    return dest


def sources_of(feature: str, strict_lagged: list[str]) -> list[tuple[str, int]]:
    if feature in NO_SOURCE:
        return []
    if feature in DERIVED_SOURCES:
        src = DERIVED_SOURCES[feature]
    elif feature in STATION_COLUMNS:
        src = [(feature, 0)]
    elif "_lag" in feature and feature.rsplit("_lag", 1)[0] in STATION_COLUMNS:
        col, k = feature.rsplit("_lag", 1)
        src = [(col, int(k))]
    else:
        raise SystemExit(f"no source mapping for feature {feature!r}; extend DERIVED_SOURCES")
    if feature in strict_lagged:  # strict info set shifted this tendency one record back
        src = [(c, k + 1) for c, k in src]
    return src


DECIMALS = 9  # contributions, scores, base values and margins are rounded to this many decimals (method.decimals)


def contributions(name: str, model, X: np.ndarray):
    """Exact additive attributions in logit units: (contributions, intercept/base, logit, max additivity gap, method).
    The logit is the model's own margin (decision_function / output_margin), exported per case as `margin` so that
    additivity can be checked where the score saturates (p(1-p) < 1e-6 makes logit(score) useless)."""
    if name == "logistic":
        scaler, lr = model.named_steps["standardscaler"], model.named_steps["logisticregression"]
        c = (X - scaler.mean_) / scaler.scale_ * lr.coef_[0]
        base = np.full(len(X), lr.intercept_[0])
        logit = model.decision_function(X)
        method = {"id": "linear-logit", "label": "standardised feature value x logistic-regression coefficient "
                  "(logit contribution)", "additive": True, "scale": "logit"}
    else:
        import xgboost as xgb
        booster = model.get_booster()
        out = booster.predict(xgb.DMatrix(X), pred_contribs=True)  # TreeSHAP, last column = bias
        c, base = out[:, :-1], out[:, -1]
        logit = booster.predict(xgb.DMatrix(X), output_margin=True)
        method = {"id": "treeshap", "label": "TreeSHAP (XGBoost pred_contribs, exact for trees; logit margin)",
                  "additive": True, "scale": "logit"}
    # in float64: TreeSHAP returns float32, and a float32 sum understates the gap that a checker summing the exported
    # values exactly sees (DWD 01580 k6 XGBoost: 1.91e-6 declared in float32, 2.03e-6 exact)
    c, base, logit = (np.asarray(a, dtype=np.float64) for a in (c, base, logit))
    gap = float(np.max(np.abs(base + c.sum(axis=1) - logit)))
    assert gap < 1e-4, f"{name}: contributions do not add up to the logit (max gap {gap})"
    method["decimals"] = DECIMALS
    return c, base, logit, gap, method


def select_cases(te, logistic_scores: np.ndarray, mode: str, n_random: int, seed: int) -> dict[int, str]:
    """Row index -> selection label. 'all': every test row. 'sample': n_random rows drawn with a fixed seed,
    plus the 3 most confident TP, FP and FN of the logistic model (same rows for every model)."""
    if mode == "all":
        return {i: "all" for i in range(len(te))}
    y = te["y_event"].to_numpy()
    pred = logistic_scores >= 0.5
    order = np.argsort(-logistic_scores, kind="stable")
    sel = {}
    for label, mask, rank in (("true_positive", (y == 1) & pred, order), ("false_positive", (y == 0) & pred, order),
                              ("false_negative", (y == 1) & ~pred, order[::-1])):
        for i in [int(i) for i in rank if mask[i]][:3]:
            sel.setdefault(i, label)
    rng = np.random.default_rng(seed)
    for i in rng.choice(len(te), size=min(n_random, len(te)), replace=False):
        sel.setdefault(int(i), "random")
    return dict(sorted(sel.items()))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--task", default="precip")
    ap.add_argument("--horizon", type=int, default=1)
    ap.add_argument("--features", choices=["raw", "combined"], default="combined")
    ap.add_argument("--models", default="logistic", help="comma-separated: logistic,xgboost")
    ap.add_argument("--cases", choices=["all", "sample"], default="all")
    ap.add_argument("--n-random", type=int, default=200)
    ap.add_argument("--seed", type=int, default=20261111)
    ap.add_argument("--commit", default=None, help=f"commit of {HARNESS_BRANCH} (default: its current tip)")
    ap.add_argument("--out-dir", type=Path, required=True)
    a = ap.parse_args()

    commit = a.commit or git("rev-parse", "--short=10", HARNESS_BRANCH).strip()
    hdir = extract_harness(commit)
    sys.path.insert(0, str(hdir))
    h = importlib.import_module("exp_harness")
    wu = importlib.import_module("weather_exp_utils")
    metrics = json.loads((hdir / Path(METRICS).name).read_text(encoding="utf-8"))
    key = f"k{a.horizon}"
    res = metrics["results"][a.task][key]
    assert metrics["meta"]["info_set"] == "strict" and metrics["meta"]["data_md5"] == h.DATA_MD5
    assert res["all"]["protocol"] == "train < 2022, test >= 2023", res["all"]["protocol"]

    t0 = time.time()
    df = h.load_station()
    frame, raw, comb = h.build_frame(df, a.task, horizon=a.horizon, info_set="strict")
    feats = comb if a.features == "combined" else raw
    assert feats == res["features"][a.features], "feature list differs from the metrics file"
    m = wu.year_split_masks(frame, val_year=2022, test_start_year=2023)  # as e046 folds_holdout
    tr, te = frame[m["train"]], frame[m["test"]].reset_index(drop=True)
    assert len(te) == res["all"]["test_rows"], (len(te), res["all"]["test_rows"])
    X = te[feats].to_numpy(float)

    models = h.make_models(tr["y_event"].to_numpy())
    fitted, scores = {}, {}
    for name in ["logistic"] + [x for x in a.models.split(",") if x != "logistic"]:
        s_, fit_s = h.fit_predict(models[name], tr, te, feats)
        got, expected = float(h.ap(te["y_event"].to_numpy(), s_)), res["all"]["pooled_AP"][f"{name}_{a.features}"]
        print(f"{a.task} k={a.horizon} {name}: reproduced AP {got:.6f}, metrics file {expected:.6f}, "
              f"{len(te)} test rows, fit {fit_s} s", flush=True)
        if abs(got - expected) > 1e-6:
            raise SystemExit(f"{name}: AP does not match the metrics file; not exporting")
        fitted[name], scores[name] = models[name], (s_, got, expected)

    selection = select_cases(te, scores["logistic"][0], a.cases, a.n_random, a.seed)
    stamps = df.sort_values("timestamp")["timestamp"].reset_index(drop=True)
    row_of = {t: i for i, t in enumerate(stamps)}
    strict_lagged = frame.attrs["strict_changes"]["lagged"]
    feat_sources = {f: sources_of(f, strict_lagged) for f in feats}
    a.out_dir.mkdir(parents=True, exist_ok=True)

    for name in [x for x in a.models.split(",")]:
        model, (sc, got, expected) = fitted[name], scores[name]
        idx = np.array(list(selection))
        contrib, base, logit, gap, method = contributions(name, model, X[idx])
        predicted = (sc[idx] >= 0.5).astype(int)
        cases = []
        for n, i in enumerate(idx):
            r = te.iloc[i]
            row = row_of[r["timestamp"]]
            attributions = [{"feature": f, "contribution": round(float(contrib[n, j]), DECIMALS),
                             "sources": [{"column": c, "time": stamps[row - k].strftime(FMT), "lag_records": k}
                                         for c, k in feat_sources[f]]} for j, f in enumerate(feats)]
            cases.append({"reference_time": r["timestamp"].strftime(FMT), "valid_time": r["label_ts"].strftime(FMT),
                          "score": round(float(sc[i]), DECIMALS), "predicted": int(predicted[n]),
                          "actual": int(r["y_event"]), "selection": selection[int(i)],
                          "base_value": round(float(base[n]), DECIMALS),
                          "margin": round(float(logit[n]), DECIMALS), "attributions": attributions})
        run_id = f"e046-{a.task}-k{a.horizon}-{name}-{a.features}" + ("" if a.cases == "all" else "-sample")
        export = {
            "format": "twinodis-attributions/1",
            "run": {"id": run_id, "experiment": "E046", "script": "scripts/e046_horizon.py",
                    "git_sha": metrics["meta"]["git_sha"], "scripts_dirty": metrics["meta"]["scripts_dirty"],
                    "data_md5": h.DATA_MD5, "source_file": h.SOURCE, "station": "mesochorio",
                    "task": a.task, "target": f"{h.TARGETS[a.task][0]} > {h.TARGETS[a.task][1]} at t+{a.horizon}",
                    "horizon_steps": a.horizon, "info_set": "strict", "model": name, "label_rule": LABEL_RULE,
                    "feature_set": a.features, "train": "years < 2022", "test": "years >= 2023",
                    "cases": (f"all {len(te)} test reference times" if a.cases == "all" else
                              f"{a.n_random} random test reference times (seed {a.seed}) + the 3 most confident TP, "
                              f"FP and FN of the logistic model"),
                    "reproduced_by": "pipeline/export_attributions.py",
                    "harness_commit": commit, "reproduced_ap": round(got, 6), "metrics_ap": expected,
                    "additivity_max_gap": gap, "started": metrics["meta"]["started"]},
            "method": method,
            "cases": cases,
        }
        out = a.out_dir / f"{run_id}.json"
        text = json.dumps(export, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        out.write_text(text, encoding="utf-8")
        print(f"{out}: {len(cases)} cases x {len(feats)} features = {len(cases) * len(feats)} attributions, "
              f"{len(text) / 1e6:.1f} MB, md5 {hashlib.md5(text.encode()).hexdigest()}, additivity gap {gap:.2e}, "
              f"{time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
