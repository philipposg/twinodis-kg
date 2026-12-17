"""Signature competency questions S1-S3: SPARQL vs an independent pandas answer.

  S1 gap-lag ages     queries/S1_gap_lag_ages.rq     lag inputs whose source reading is older than the nominal 10*L min
  S2 flagged top-3    queries/S2_flagged_top3.rq     forecasts with a DQV-flagged reading among their top-3 inputs
  S3 D6, all layers  queries/S3_d6_all_layers.rq   logistic vs XGBoost dominant input on positive cases, 3 levels
  S3b marginals       queries/S3b_d6_marginals.rq   per-run dominant-feature counts -> chance baselines for S3

The pandas side reads only the attribution exports (kg_build/exports/e046-*-combined.json) and the cleaned CSV
(Mesochorio rows: timestamps and the rain-rate rule for the flags). It does not read the RDF, does not use
station_lifting's offset or IRI functions, and re-derives the lag sources from the CSV record order instead of
trusting the export's `sources[].time` (disagreements are counted). It implements the logger's DST rule itself:
summer time strictly after 02:00 local on the last Sunday of March (the logger goes 01:50 -> 03:00).

Modes
  slice   lift the export cases inside a few short windows (DST switch, flagged readings, the longest logging gap of
          the test period) into a scratch Oxigraph store together with the value-free station observations of the
          same windows, run the four queries, and compare with pandas restricted to the same cases
  full    pandas over all 16 layers; with --sparql-url, also run the queries against that endpoint (the private
          QLever index of the 16 layers + observations + quality layer) and compare; runtimes are recorded

Only aggregate counts are written (to kg_build/val/, gitignored data stays on the cluster). No reading is copied.

    python pipeline/signature_cqs.py slice --scratch /path/to/scratch
    python pipeline/signature_cqs.py full [--sparql-url http://127.0.0.1:7019]
"""
from __future__ import annotations

import argparse
import calendar
import json
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from station_lifting import STATION, VARIABLES  # noqa: E402  (column -> IRI stem / MFAO property names; quality rule)

EXPORTS = ROOT / "kg_build" / "exports"
CSV = ROOT / "outputs" / "weather_clean_full.csv"
OBS_TTL = ROOT / "kg_build" / "mesochorio_mapped_full.ttl"
QUALITY_TTL = ROOT / "kg_build" / "mesochorio_mapped_full_quality.ttl"
QUERIES = {k: ROOT / "queries" / f for k, f in [("S1", "S1_gap_lag_ages.rq"), ("S2", "S2_flagged_top3.rq"),
                                               ("S3", "S3_d6_all_layers.rq"), ("S3b", "S3b_d6_marginals.rq")]}
MESOCHORIO = "ΜΕΣΟΧΩΡΙΟ_ALL_YEARS.xlsx"
SPIKE = STATION.get("quality", {}).get("rain_rate_spike", float("inf"))  # mm/h; the Crete quality rule
MFAO = "https://w3id.org/twinodis/mfao#"
TASKS, HORIZONS, MODELS = ("precip", "wind"), (1, 6, 18, 36), ("logistic", "xgboost")


# ---------------------------------------------------------------- independent time handling

def last_sunday(year: int, month: int) -> datetime:
    day = max(d for d in range(1, calendar.monthrange(year, month)[1] + 1)
              if calendar.weekday(year, month, d) == calendar.SUNDAY)
    return datetime(year, month, day)


def to_utc(t: datetime, clock: str = "local-eu-dst") -> datetime:
    """clock "utc" (station configuration time.clock): t is already UTC. Otherwise Davis logger local time -> UTC: +03:00 strictly after 02:00 on the last Sunday of March, until 02:00 on
    the last Sunday of October (the repeated autumn hour does not occur in the test period)."""
    if clock == "utc":
        return t
    start = last_sunday(t.year, 3) + timedelta(hours=2)
    end = last_sunday(t.year, 10) + timedelta(hours=2)
    return t - timedelta(hours=3 if start < t < end else 2)


def parse(s: str) -> datetime:
    return datetime.fromisoformat(s)


# ---------------------------------------------------------------- station facts from the CSV

def station_records():
    df = pd.read_csv(CSV, usecols=["source_file", "timestamp", "rain_rate"])
    df = df[df["source_file"] == MESOCHORIO]
    ts = pd.to_datetime(df["timestamp"])
    order = ts.sort_values()
    times = [t.to_pydatetime() for t in order]
    position = {t: i for i, t in enumerate(times)}
    flagged = {("rain_rate", t.to_pydatetime()) for t in ts[df["rain_rate"] > SPIKE]}
    return times, position, flagged


# ---------------------------------------------------------------- pandas side

def load_export(path: Path, keep=None) -> dict:
    ex = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
    if keep is not None:
        ex["cases"] = [c for c in ex["cases"] if keep(parse(c["reference_time"]))]
    return ex


def feature_info(a: dict) -> tuple[frozenset, frozenset, frozenset]:
    """(variables, observations, (column, lag) signatures) of one attribution."""
    src = a["sources"]
    return (frozenset(MFAO + VARIABLES[s["column"]][1] for s in src),
            frozenset((s["column"], parse(s["time"])) for s in src),
            frozenset((s["column"], s.get("lag_records")) for s in src))


def per_run(ex: dict, times, position, flagged, clock: str = "local-eu-dst") -> dict:
    run = ex["run"]["id"]
    s1 = {"run": run, "forecasts": 0, "forecastsAffected": 0, "lagAttributionsAffected": 0}
    s1_extra = {"lag_attributions": 0, "export_source_time_differs_from_csv": 0, "max_excess_min": 0,
                "excess_min_histogram": Counter(), "affected_by_lag": Counter(), "lag_attributions_by_lag": Counter()}
    s2 = defaultdict(lambda: {"forecastsTouching": set(), "forecastsTop3": set(), "bestRank": None})
    tops = {}  # positive cases: ref -> list of (feature, variables, observations, signature)
    for c in ex["cases"]:
        ref = parse(c["reference_time"])
        s1["forecasts"] += 1
        atts = c["attributions"]
        affected = False
        for a in atts:
            src = a["sources"]
            if len(src) != 1 or not src[0].get("lag_records"):
                continue
            lag = int(src[0]["lag_records"])
            s1_extra["lag_attributions"] += 1
            s1_extra["lag_attributions_by_lag"][lag] += 1
            exported = parse(src[0]["time"])
            from_csv = times[position[ref] - lag]
            if exported != from_csv:
                s1_extra["export_source_time_differs_from_csv"] += 1
            age = (to_utc(ref, clock) - to_utc(exported, clock)).total_seconds() / 60
            if age != 10 * lag:
                affected = True
                s1["lagAttributionsAffected"] += 1
                s1_extra["affected_by_lag"][lag] += 1
                excess = int(age - 10 * lag)
                s1_extra["max_excess_min"] = max(s1_extra["max_excess_min"], excess)
                s1_extra["excess_min_histogram"][bucket(excess)] += 1
        s1["forecastsAffected"] += affected

        mags = [abs(a["contribution"]) for a in atts]
        for a, m in zip(atts, mags):
            hits = {(s["column"], parse(s["time"])) for s in a["sources"]} & flagged
            for col in {h[0] for h in hits}:
                rank = 1 + sum(1 for x in mags if x > m)
                r = s2[MFAO + VARIABLES[col][1]]
                r["forecastsTouching"].add(ref)
                if rank <= 3:
                    r["forecastsTop3"].add(ref)
                r["bestRank"] = rank if r["bestRank"] is None else min(r["bestRank"], rank)

        if int(c.get("actual") or 0) == 1:
            top = max(mags)
            tops[ref] = [(a["feature"], *feature_info(a)) for a, m in zip(atts, mags) if m == top]
    s1_extra["excess_min_histogram"] = dict(sorted(s1_extra["excess_min_histogram"].items()))
    s1_extra["affected_by_lag"] = dict(sorted(s1_extra["affected_by_lag"].items()))
    s1_extra["lag_attributions_by_lag"] = dict(sorted(s1_extra["lag_attributions_by_lag"].items()))
    s2_rows = [{"run": run, "variable": v, "forecastsTouching": len(r["forecastsTouching"]),
                "forecastsTop3": len(r["forecastsTop3"]), "bestRank": r["bestRank"]} for v, r in sorted(s2.items())]
    marg = Counter(f for t in tops.values() for f, *_ in t)
    s3b = [{"run": run, "feature": f, "cases": n} for f, n in sorted(marg.items())]
    return {"s1": s1, "s1_extra": s1_extra, "s2": s2_rows, "s3b": s3b, "tops": tops}


def bucket(m: int) -> str:
    for lo, hi in [(1, 10), (11, 60), (61, 1440)]:
        if lo <= m <= hi:
            return f"{lo}-{hi}"
    return ">1440" if m > 0 else str(m)


def d12(config: str, L: dict, X: dict) -> tuple[dict, dict]:
    refs = sorted(set(L["tops"]) & set(X["tops"]))
    row = {"config": config, "positiveCases": len(refs), "sameFeature": 0, "sharedVariable": 0,
           "sharedObservation": 0, "tiedL": 0, "tiedX": 0}
    for r in refs:
        tl, tx = L["tops"][r], X["tops"][r]
        row["sameFeature"] += any(a[0] == b[0] for a in tl for b in tx)
        row["sharedVariable"] += any(a[1] & b[1] for a in tl for b in tx)
        row["sharedObservation"] += any(a[2] & b[2] for a in tl for b in tx)
        row["tiedL"] += len(tl) > 1
        row["tiedX"] += len(tx) > 1
    # chance baseline: the two dominant-feature choices drawn independently from each model's marginal
    info = {}
    for t in (L, X):
        for top in t["tops"].values():
            for f, v, _, sig in top:
                info[f] = (v, sig)
    pl = Counter(f for r in refs for f, *_ in L["tops"][r])
    px = Counter(f for r in refs for f, *_ in X["tops"][r])
    nl, nx = sum(pl.values()), sum(px.values())
    chance = {"sameFeature": 0.0, "sharedVariable": 0.0, "sharedObservation": 0.0}
    for g, a in pl.items():
        for h, b in px.items():
            w = a / nl * b / nx
            chance["sameFeature"] += w * (g == h)
            chance["sharedVariable"] += w * bool(info[g][0] & info[h][0])
            chance["sharedObservation"] += w * bool(info[g][1] & info[h][1])
    n = row["positiveCases"] or 1
    extra = {"config": config, "positive_only_in_one_model": len(set(L["tops"]) ^ set(X["tops"])),
             "observed_share": {k: row[k] / n for k in chance}, "chance_share": chance,
             "dominant_features_logistic": dict(pl.most_common(5)), "dominant_features_xgboost": dict(px.most_common(5))}
    return row, extra


def parametrised(name: str, ref: str, station: str, instant: str) -> str:
    """D3 and D4 name one Crete reference time, D6/D6b two Crete run IRIs: fill in another station's
    (used by pipeline/dwd_station.py and demo/run_demo.py)."""
    q = (ROOT / "queries" / name).read_text(encoding="utf-8")
    if name.startswith("D3"):
        q = q.replace('"2023-06-02T21:00:00+03:00"', f'"{ref}"')
    if name.startswith("D4"):
        q = q.replace("<https://w3id.org/twinodis/data/mesochorio/t_20230602T2050>", f"<{instant}>")
    if name.startswith("D6"):
        q = q.replace("/xai/e046-precip-k1-", f"/xai/{station}-precip-k1-")
    return q


D_QUERIES = ["D1_provenance.rq", "D2_quality.rq", "D3_inputs_with_time_and_unit.rq", "D4_derived_values.rq",
             "D5_station_locations.rq", "D6_model_disagreement.rq", "D6b_shared_variable.rq"]


def d_pandas(cfg: dict, model_df: pd.DataFrame, ex: list, pd_ans: dict, first_pos: pd.Timestamp) -> dict:
    """Expected row counts of D1-D6b, computed from the frame and the exports, not from the RDF.
    An observation exists in the station graph iff its value is not NaN in model_df (codes and implausible
    values masked); xai:refersToObservation links regardless, so D2/D3/D4 count only existing ones."""
    have = {(c, t.to_pydatetime()) for c in cfg["variables"] for t in model_df.loc[model_df[c].notna(), "timestamp"]}
    flagged = pd_ans["_flagged"]
    out = {"D1": sum(len(e["cases"]) for _, e in ex), "D2": 0, "D3": 0}
    for _, e in ex:
        for c in e["cases"]:
            at_ref = pd.Timestamp(c["reference_time"]) == first_pos
            for a in c["attributions"]:
                obs = {(s["column"], parse(s["time"])) for s in a["sources"]} & have
                out["D2"] += len(obs & flagged)
                # the bridge writes xai:hasLag (lag 0 included) for a single-source feature
                lag = len(a["sources"]) == 1 and a["sources"][0].get("lag_records") is not None
                if at_ref and lag:
                    out["D3"] += len(obs)
    row = model_df.loc[model_df["timestamp"] == first_pos].iloc[0]
    out["D4"] = sum(int(pd.notna(row[s])) for v, srcs in cfg["derived_from"].items() if pd.notna(row[v])
                     for s in srcs)
    out["D5"] = 1  # one station, one sensor node (station_lifting: sosa:hosts ex:sensor)
    L, X = pd_ans["_runs"][(1, "logistic")], pd_ans["_runs"][(1, "xgboost")]
    out["D6"] = sum(len(L["tops"][r]) * len(X["tops"][r]) for r in set(L["tops"]) & set(X["tops"]))
    out["D6b"] = d12("k1", L, X)[0]["sharedVariable"]
    return out


def pandas_answers(keep=None, log=print) -> dict:
    times, position, flagged = station_records()
    out = {"S1": [], "S1_extra": {}, "S2": [], "S3": [], "S3_extra": [], "S3b": [], "flagged_readings": len(flagged)}
    for task in TASKS:
        for k in HORIZONS:
            res = {}
            for model in MODELS:
                t0 = time.time()
                ex = load_export(EXPORTS / f"e046-{task}-k{k}-{model}-combined.json", keep)
                res[model] = per_run(ex, times, position, flagged)
                out["S1"].append(res[model]["s1"])
                out["S1_extra"][ex["run"]["id"]] = res[model]["s1_extra"]
                out["S2"] += res[model]["s2"]
                out["S3b"] += res[model]["s3b"]
                log(f"  pandas {ex['run']['id']}: {len(ex['cases'])} cases [{time.time() - t0:.1f} s]")
                del ex
            row, extra = d12(f"e046-{task}-k{k}-combined", res["logistic"], res["xgboost"])
            out["S3"].append(row)
            out["S3_extra"].append(extra)
    return out


# ---------------------------------------------------------------- SPARQL side

def value(term):
    v = getattr(term, "value", term)
    try:
        return int(v)
    except (TypeError, ValueError):
        return v


def sparql_oxigraph(store, query: str) -> list[dict]:
    res = store.query(query)
    names = [v.value for v in res.variables]
    return [{n: (value(row[n]) if row[n] is not None else None) for n in names} for row in res]


def sparql_http(url: str, query: str, token: str | None) -> list[dict]:
    # "timeout" lifts QLever's 30 s default; other engines ignore the extra parameter
    data = urllib.parse.urlencode({"query": query, "timeout": "3600s"}).encode()
    req = urllib.request.Request(url, data=data, headers={"Accept": "application/sparql-results+json",
                                                          "Content-Type": "application/x-www-form-urlencoded"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=3600) as r:
        j = json.load(r)
    return [{n: value(b[n]["value"]) if n in b else None for n in j["head"]["vars"]} for b in j["results"]["bindings"]]


def run_queries(run_one) -> tuple[dict, dict]:
    answers, seconds = {}, {}
    for key, path in QUERIES.items():
        t0 = time.time()
        answers[key] = run_one(path.read_text(encoding="utf-8"))
        seconds[key] = round(time.time() - t0, 2)
        print(f"  SPARQL {key}: {len(answers[key])} rows [{seconds[key]} s]", flush=True)
    return answers, seconds


KEYS = {"S1": ("run",), "S2": ("run", "variable"), "S3": ("config",), "S3b": ("run", "feature")}


def compare(pd_ans: dict, sq_ans: dict) -> dict:
    report = {}
    for q, keys in KEYS.items():
        a = {tuple(r[k] for k in keys): r for r in pd_ans[q]}
        b = {tuple(r[k] for k in keys): r for r in sq_ans[q]}
        diffs = []
        for key in sorted(set(a) | set(b), key=str):
            ra, rb = a.get(key), b.get(key)
            if rb is None and ra is not None and all(ra[c] == 0 for c in ra if c not in keys):
                continue  # an empty group: SPARQL's GROUP BY has no row where pandas has zeros
            if ra is None or rb is None:
                diffs.append({"key": key, "pandas": ra, "sparql": rb})
                continue
            bad = {c: (ra[c], rb.get(c)) for c in ra if c not in keys and ra[c] != rb.get(c)}
            if bad:
                diffs.append({"key": key, "differences": bad})
        report[q] = {"rows_pandas": len(a), "rows_sparql": len(b), "mismatches": diffs[:20],
                     "mismatch_count": len(diffs), "agree": not diffs}
        print(f"  {q}: {len(a)} pandas rows, {len(b)} SPARQL rows -> "
              f"{'AGREE' if not diffs else f'{len(diffs)} MISMATCHES'}", flush=True)
    return report


# ---------------------------------------------------------------- slice

def windows(times) -> list[tuple[datetime, datetime]]:
    """One day around: the DST switch, the two flagged test-period readings, the longest logging gap of the test
    period, and the day with the most positive wind cases at k = 1 (so S3 sees both tasks); reference times inside
    are kept."""
    test = [t for t in times if datetime(2023, 1, 1) <= t < datetime(2023, 6, 21)]
    gap_end = max(range(1, len(test)), key=lambda i: test[i] - test[i - 1])
    g = test[gap_end]
    wind = json.loads((EXPORTS / "e046-wind-k1-logistic-combined.json").read_text(encoding="utf-8"))
    day = Counter(parse(c["reference_time"]).date() for c in wind["cases"] if c.get("actual") == 1).most_common(1)[0][0]
    w = datetime(day.year, day.month, day.day)
    return [(datetime(2023, 3, 25, 12), datetime(2023, 3, 26, 12)),
            (datetime(2023, 6, 2, 12), datetime(2023, 6, 3, 12)),
            (g - timedelta(hours=6), g + timedelta(hours=18)),
            (w, w + timedelta(days=1))]


def slice_observations(src: Path, dst: Path, lo_hi: list[tuple[datetime, datetime]]) -> int:
    """Copy the prefix header and the blocks whose subject time falls in a window (with one day of lag margin);
    sosa:hasSimpleResult lines are dropped, so the slice holds no reading."""
    import re
    subj = re.compile(r"^ex:(?:t|obs_[a-z]+)_(\d{8}T\d{4})\b")
    spans = [(lo - timedelta(days=1), hi) for lo, hi in lo_hi]
    kept = 0
    with open(src, encoding="utf-8") as f, open(dst, "w", encoding="utf-8") as out:
        block: list[str] = []

        def flush():
            nonlocal kept
            if not block:
                return
            m = subj.match(block[0])
            if m:
                t = datetime.strptime(m.group(1), "%Y%m%dT%H%M")
                if not any(lo <= t <= hi for lo, hi in spans):
                    return
                kept += 1
            out.writelines(l for l in block if not (l.lstrip().startswith("sosa:hasSimpleResult") and l.rstrip().endswith(";")))
            out.write("\n")

        for line in f:
            if line.strip():
                block.append(line)
            else:
                flush()
                block = []
        flush()
    return kept


def slice_mode(scratch: Path) -> dict:
    import pyoxigraph as ox
    from bridge_attributions import lift
    scratch.mkdir(parents=True, exist_ok=True)
    times, _, _ = station_records()
    win = windows(times)
    print("windows:", [(str(a), str(b)) for a, b in win], flush=True)

    def keep(t):
        return any(a <= t <= b for a, b in win)

    t0 = time.time()
    pd_ans = pandas_answers(keep)
    print(f"pandas [{time.time() - t0:.1f} s]", flush=True)

    exports = []
    for task in TASKS:
        for k in HORIZONS:
            for model in MODELS:
                p = EXPORTS / f"e046-{task}-k{k}-{model}-combined.json"
                ex = json.loads(p.read_text(encoding="utf-8"))
                ex["cases"] = [c for c in ex["cases"] if keep(parse(c["reference_time"]))]
                q = scratch / p.name
                q.write_text(json.dumps(ex), encoding="utf-8")
                exports.append((q, ex))
    layers = scratch / "slice_layers.ttl"
    lift(exports, layers)
    del exports
    obs = scratch / "slice_observations.ttl"
    print("observation blocks kept:", slice_observations(OBS_TTL, obs, win), flush=True)

    store_dir = scratch / "oxigraph"
    if store_dir.exists():
        import shutil
        shutil.rmtree(store_dir)
    store = ox.Store(str(store_dir))
    for f in (layers, obs, QUALITY_TTL):
        store.bulk_load(path=str(f), format=ox.RdfFormat.TURTLE)
    print(f"store: {len(store)} triples", flush=True)
    sq_ans, seconds = run_queries(lambda q: sparql_oxigraph(store, q))
    return {"mode": "slice", "windows": [(str(a), str(b)) for a, b in win], "triples": len(store),
            "oxigraph_seconds": seconds, "comparison": compare(pd_ans, sq_ans), "pandas": strip(pd_ans)}


def strip(ans: dict) -> dict:
    return {k: v for k, v in ans.items()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["slice", "full"])
    ap.add_argument("--scratch", type=Path, help="slice: working directory (exports subset, TTL, Oxigraph store)")
    ap.add_argument("--sparql-url", help="full: SPARQL endpoint to compare against (private QLever)")
    ap.add_argument("--token", help="access token of the endpoint, if any")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--exports", type=Path, default=ROOT / "kg_build" / "exports",
                    help="directory of the e046-*-combined.json exports (default kg_build/exports)")
    a = ap.parse_args()
    globals()["EXPORTS"] = a.exports
    if a.mode == "slice":
        if not a.scratch:
            ap.error("slice needs --scratch")
        report = slice_mode(a.scratch)
    else:
        t0 = time.time()
        pd_ans = pandas_answers()
        report = {"mode": "full", "pandas_seconds": round(time.time() - t0, 1), "pandas": pd_ans}
        if a.sparql_url:
            sq_ans, seconds = run_queries(lambda q: sparql_http(a.sparql_url, q, a.token))
            report.update({"sparql_url": a.sparql_url, "sparql_seconds": seconds,
                           "comparison": compare(pd_ans, sq_ans)})
    ok = all(r["agree"] for r in report.get("comparison", {}).values())
    out = a.json or ROOT / "kg_build" / "val" / f"signature_cqs_{a.mode}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1, default=str))
    verdict = ("no SPARQL comparison (pandas only)" if "comparison" not in report
               else "ALL AGREE" if ok else "DISAGREEMENTS")
    print(f"written {out}; {verdict}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
