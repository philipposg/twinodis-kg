"""Lift E013 local explanations (metrics.json) into xai:FeatureInfluence triples.

The attributions are NOT SHAP values. scripts/e013_xai_local_cases.py fits a
StandardScaler + LogisticRegression rain-event classifier and reports, per feature,
standardised value x coefficient: an exact additive decomposition of the logit for a
linear model. Each influence records that method, the raw feature name and the lag.

Time semantics (scripts/weather_exp_utils.py, build_feature_frame): the case
`timestamp` is the time the features are read at (the forecast's reference time); the
target is rain_rate on the NEXT record (the valid time). build_feature_frame drops rows
whose step to the next record exceeds 2 x cadence, so the target is at most 20 min ahead.
A feature `x_lagk` is x on the k-th PREVIOUS record, and that backward step is not checked:
a lag can cross a logging gap. The lagged record's time is therefore looked up in the
cleaned CSV, never computed as t - k x 10 min. (For the nine E013 cases all lags are exactly
10/20/30 min back.) E013 applied no extra cleaning (no sentinel
replacements, same 449,335 Mesochorio rows), so the CSV row order is the model's row order.

Each influence links with xai:refersToObservation to the station observation it was computed
from, using the deterministic IRIs of station_lifting.py; the station graph does not need to
be loaded to write the link, but must be loaded to follow it.
"""
import argparse
import json
from pathlib import Path

import pandas as pd

from bridge_attributions import check, lift
from station_lifting import (CLEAN_CSV_MD5, REPO_ROOT, VARIABLES, add_out_dir_arg, file_md5,
                            load_clean_station, out_path)

METRICS = REPO_ROOT / "outputs" / "experiments" / "e013" / "metrics.json"
SCRIPT = "scripts/e013_xai_local_cases.py"
OUT_NAME = "xai_explanations_mapped.ttl"
STATION_ID = "mesochorio"

ATTRIBUTION_METHOD = "standardised feature value x logistic-regression coefficient (logit contribution)"

def split_lag(feature: str) -> tuple[str, int]:
    if "_lag" in feature:
        base, lag = feature.rsplit("_lag", 1)
        if lag.isdigit():
            return base, int(lag)
    return feature, 0


def to_export(data: dict, metrics_json_path: Path) -> dict:
    """E013 metrics.json -> twinodis-attributions/1."""
    station = load_clean_station(data["source_file"]).sort_values("timestamp").reset_index(drop=True)
    if len(station) != data["cleaning_report"]["rows_after_cleaning"]:
        raise SystemExit(f"CSV has {len(station)} rows, E013 had {data['cleaning_report']['rows_after_cleaning']}")
    row_of = pd.Series(station.index, index=station["timestamp"])
    fmt = "%Y-%m-%d %H:%M:%S"
    cases = []
    for case_type, instances in data["cases"].items():
        for inst in instances:
            ts = pd.Timestamp(inst["timestamp"])
            row = int(row_of[ts])
            attributions = []
            for contrib in inst["top_contributions"]:
                base, lag = split_lag(contrib["feature"])
                if base not in VARIABLES:
                    raise SystemExit(f"E013 feature {contrib['feature']!r} has no station column")
                src = station.iloc[row - lag]
                # A missing reading has no observation in the station graph: no source, no link.
                sources = [] if pd.isna(src[base]) else [
                    {"column": base, "time": src["timestamp"].strftime(fmt), "lag_records": lag}]
                attributions.append({"feature": contrib["feature"], "contribution": contrib["contribution"],
                                     "sources": sources})
            cases.append({"reference_time": ts.strftime(fmt),
                          "valid_time": station["timestamp"].iloc[row + 1].strftime(fmt),
                          "score": inst["score"], "predicted": inst["predicted"], "actual": inst["actual"],
                          "selection": case_type, "attributions": attributions})
    return {
        "format": "twinodis-attributions/1",
        "run": {"id": "e013", "experiment": "E013", "script": SCRIPT, "data_md5": CLEAN_CSV_MD5,
                "source_file": data["source_file"], "station": STATION_ID, "task": "precip",
                "target": "rain_rate > 0 on the next record", "horizon_steps": 1,
                "label_rule": "label = next record of the station in time order (shift(-1)); elapsed time not checked",
                "info_set": "legacy (build_feature_frame)", "model": "logistic",
                "train": "years < 2022", "test": "2023",
                "metrics_file": str(metrics_json_path.relative_to(REPO_ROOT)),
                "metrics_md5": file_md5(metrics_json_path)},
        "method": {"id": "linear-logit", "label": ATTRIBUTION_METHOD, "additive": True, "scale": "logit"},
        "cases": cases,
    }


def semanticize_explanations(metrics_json_path: Path, output_ttl: Path):
    data = json.loads(metrics_json_path.read_text())
    if data.get("input") != "outputs/weather_clean_full.csv" or data.get("source_file") != "ΜΕΣΟΧΩΡΙΟ_ALL_YEARS.xlsx":
        raise SystemExit("bridge expects E013 run on the cleaned CSV, Mesochorio rows")
    if data.get("cleaning_report", {}).get("sentinel_replacements"):
        raise SystemExit("E013 replaced sentinel values; CSV values no longer match the model input")
    export = to_export(data, metrics_json_path)
    export_path = output_ttl.with_name("e013_attributions.json")
    export_path.write_text(json.dumps(export, indent=1, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    check(export, export_path)
    lift([(export_path, export)], output_ttl)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_out_dir_arg(parser)
    args = parser.parse_args()
    semanticize_explanations(METRICS, out_path(args.out_dir, OUT_NAME))
