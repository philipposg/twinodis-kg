"""Benchmark the full knowledge graph in a disk-backed SPARQL store (Oxigraph, via pyoxigraph).

Loads every lifted file (all stations in full, explanations,
harvests, ontology) into an on-disk Oxigraph store, then times queries against the store reopened
read-only (as a server would use it):

  CQ1-CQ6  the six competency queries, read from sparql_app.py so the benchmark runs exactly what
           the endpoint offers;
  S1-S5    full-archive queries the competency set does not exercise at observation scale.

Each query is run cold (store reopened, its files evicted from the page cache with posix_fadvise) and
then --runs times warm; the report gives cold time, warm median and minimum, row count, and the 1-minute
load average before and after (the host may be shared).

    python pipeline/benchmark_store.py --store kg_build/oxigraph --json kg_build/bench/oxigraph.json
"""
import argparse
import json
import os
import platform
import re
import resource
import shutil
import statistics
import subprocess
import time
from pathlib import Path

import pyoxigraph as ox

HERE = Path(__file__).resolve().parent
KG = HERE.parent / "kg_build"
DEFAULT_FILES = [HERE.parent / "ontology" / "meteorology_v1.ttl"] + [KG / f for f in (
    "mesochorio_mapped_full.ttl", "roymata_mapped.ttl", "march_may_mapped.ttl",
    "papadogiannaki_meteo_mapped.ttl", "agri_impact_mapped.ttl", "xai_explanations_mapped.ttl",
    "mesochorio_mapped_full_quality.ttl", "roymata_mapped_quality.ttl", "march_may_mapped_quality.ttl",
    "xai_e046_precip_k1_mapped.ttl", "xai_e046_precip_k1_xgboost_mapped.ttl", "xai_e046_samples_mapped.ttl")]
E046 = "https://w3id.org/twinodis/data/xai/e046-precip-k1-logistic-combined/"

P = """PREFIX sosa: <http://www.w3.org/ns/sosa/>
PREFIX time: <http://www.w3.org/2006/time#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
PREFIX mfao: <https://w3id.org/twinodis/mfao#>
PREFIX xai: <https://w3id.org/twinodis/xai#>
PREFIX dqv: <http://www.w3.org/ns/dqv#>
PREFIX oa: <http://www.w3.org/ns/oa#>
PREFIX prov: <http://www.w3.org/ns/prov#>
"""
SCALE_QUERIES = {
    "S1 observations per station and variable": P + """
SELECT ?sensor ?prop (COUNT(?o) AS ?n) WHERE {
  ?o sosa:madeBySensor ?sensor ; sosa:observedProperty ?prop .
} GROUP BY ?sensor ?prop ORDER BY ?sensor ?prop""",
    "S2 monthly mean temperature, Mesochorio 2022 (string filter)": P + """
SELECT ?month (AVG(?v) AS ?mean) (COUNT(?v) AS ?n) WHERE {
  ?o sosa:madeBySensor <https://w3id.org/twinodis/data/mesochorio/sensor> ;
     sosa:observedProperty mfao:Temperature ; sosa:hasSimpleResult ?v ;
     sosa:phenomenonTime/time:inXSDDateTimeStamp ?t .
  BIND(SUBSTR(STR(?t), 1, 7) AS ?month)
  FILTER(STRSTARTS(STR(?t), "2022-"))
} GROUP BY ?month ORDER BY ?month""",
    "S2b monthly mean temperature, Mesochorio 2022 (typed xsd:dateTime filter)": P + """
SELECT ?month (AVG(?v) AS ?mean) (COUNT(?v) AS ?n) WHERE {
  ?o sosa:madeBySensor <https://w3id.org/twinodis/data/mesochorio/sensor> ;
     sosa:observedProperty mfao:Temperature ; sosa:hasSimpleResult ?v ;
     sosa:phenomenonTime/time:inXSDDateTime ?t .
  FILTER(?t >= "2022-01-01T00:00:00+02:00"^^xsd:dateTime && ?t < "2023-01-01T00:00:00+02:00"^^xsd:dateTime)
  BIND(MONTH(?t) AS ?month)
} GROUP BY ?month ORDER BY ?month""",
    "S3 attributions -> source observations with a quality annotation": P + """
SELECT ?case ?feature ?contribution ?value ?note WHERE {
  ?inf xai:influences ?case ; xai:featureName ?feature ; xai:contributionValue ?contribution ;
       xai:refersToObservation ?obs .
  ?obs sosa:hasSimpleResult ?value ; dqv:hasQualityAnnotation/oa:bodyValue ?note .
} ORDER BY DESC(?contribution)""",
    "S4 all annotated rain-rate readings": P + """
SELECT ?obs ?value ?t WHERE {
  ?obs sosa:observedProperty mfao:PrecipitationRate ; sosa:hasSimpleResult ?value ;
       sosa:phenomenonTime/time:inXSDDateTimeStamp ?t ; dqv:hasQualityAnnotation ?q .
} ORDER BY ?t""",
    "E1 one E046 forecast: attributions with source readings and times": P + f"""
SELECT ?feature ?contribution ?obs ?value ?t WHERE {{
  ?inf xai:influences <{E046}forecast_20230602T2100> ; xai:featureName ?feature ;
       xai:contributionValue ?contribution .
  OPTIONAL {{ ?inf xai:refersToObservation ?obs .
             ?obs sosa:hasSimpleResult ?value ; sosa:phenomenonTime/time:inXSDDateTimeStamp ?t . }}
}} ORDER BY DESC(ABS(?contribution))""",
    "E2 E046: mean |contribution| per feature over the 2023 test year": P + f"""
SELECT ?feature (AVG(ABS(?c)) AS ?meanAbs) (COUNT(?inf) AS ?n) WHERE {{
  ?inf prov:wasGeneratedBy <{E046}run> ; xai:featureName ?feature ; xai:contributionValue ?c .
}} GROUP BY ?feature ORDER BY DESC(?meanAbs)""",
    "E3 E046 forecasts with an attribution resting on a quality-annotated reading": P + f"""
SELECT DISTINCT ?case WHERE {{
  ?inf prov:wasGeneratedBy <{E046}run> ; xai:influences ?case ; xai:refersToObservation ?obs .
  ?obs dqv:hasQualityAnnotation ?q .
}} ORDER BY ?case""",
    "D12 dominant input per 2023 rain event, logistic vs XGBoost": (HERE.parent / "queries" / "D12_model_disagreement.rq").read_text(encoding="utf-8"),
    "D12b rain events whose dominant inputs share a physical variable": (HERE.parent / "queries" / "D12b_shared_variable.rq").read_text(encoding="utf-8"),
    "S5 all readings at one instant (point lookup)": P + """
SELECT ?prop ?value WHERE {
  ?o sosa:phenomenonTime <https://w3id.org/twinodis/data/mesochorio/t_20230602T2050> ;
     sosa:observedProperty ?prop ; sosa:hasSimpleResult ?value .
}""",
}


def competency_queries() -> dict[str, str]:
    """The six queries offered by sparql_app.py (JavaScript strings with escaped newlines)."""
    src = (HERE / "sparql_app.py").read_text(encoding="utf-8")
    found = dict(re.findall(r'"(q\d)": `(.*?)`', src, re.S))
    if len(found) != 6:
        raise SystemExit(f"expected 6 competency queries in sparql_app.py, found {len(found)}")
    return {f"CQ{k[1:]}": v.replace("\\\\n", "\n") for k, v in sorted(found.items())}


def du_bytes(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def load(store_dir: Path, files: list[Path]) -> dict:
    if store_dir.exists():
        shutil.rmtree(store_dir)
    store_dir.mkdir(parents=True)
    store = ox.Store(str(store_dir))
    per_file, t0 = [], time.time()
    for f in files:
        t = time.time()
        store.bulk_load(path=str(f), format=ox.RdfFormat.TURTLE)
        per_file.append({"file": f.name, "bytes": f.stat().st_size, "seconds": round(time.time() - t, 1)})
        print(f"  loaded {f.name} in {per_file[-1]['seconds']} s", flush=True)
    store.optimize()
    store.flush()
    total = round(time.time() - t0, 1)
    n = len(store)
    del store
    return {"files": per_file, "load_seconds": total, "triples": n, "store_bytes": du_bytes(store_dir),
            "input_bytes": sum(f.stat().st_size for f in files)}


def evict_page_cache(store_dir: Path) -> None:
    """Drop the store's files from the OS page cache (POSIX_FADV_DONTNEED; no root needed for own
    files), so the next query reads from disk. Dropping the whole page cache would need root."""
    for f in store_dir.rglob("*"):
        if f.is_file():
            fd = os.open(f, os.O_RDONLY)
            try:
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            finally:
                os.close(fd)


def rewritten_queries() -> dict[str, str]:
    """Rewritten forms (queries/rewrites/*.rq): same answers as the originals, checked on the full store
    (2026-11-11); written so that Oxigraph does less work (no unbound OPTIONAL, top-k before joins,
    start from the 12 quality annotations, one grouped pass per model)."""
    return {f"{f.stem} (rewritten)": f.read_text(encoding="utf-8")
            for f in sorted((HERE.parent / "queries" / "rewrites").glob("*.rq"))}


def query_set(name: str) -> dict[str, str]:
    if name == "rewrites":
        return rewritten_queries()
    qs = {**competency_queries(), **SCALE_QUERIES}
    return {**qs, **rewritten_queries()} if name == "all+rewrites" else qs


def bench(store_dir: Path, runs: int, queries: dict[str, str]) -> list[dict]:
    """Per query: a cold run (store reopened, its files evicted from the page cache), then `runs` warm
    runs on the open store. The 1-minute load average is recorded before and after each query, since
    the machine is shared (wall times under shared load are not costs)."""
    out = []
    for name, q in queries.items():
        load_before = os.getloadavg()[0]
        evict_page_cache(store_dir)
        store = ox.Store.read_only(str(store_dir))
        t = time.perf_counter()
        rows = len(list(store.query(q)))
        cold = time.perf_counter() - t
        warm = []
        for _ in range(runs):
            t = time.perf_counter()
            list(store.query(q))
            warm.append(time.perf_counter() - t)
        del store
        out.append({"query": name, "rows": rows, "cold_ms": round(cold * 1000, 1),
                    "warm_median_ms": round(statistics.median(warm) * 1000, 1),
                    "warm_min_ms": round(min(warm) * 1000, 1),
                    "loadavg_1min_before": round(load_before, 2), "loadavg_1min_after": round(os.getloadavg()[0], 2)})
        r = out[-1]
        print(f"  {name}: {rows} rows, cold {r['cold_ms']} ms, warm median {r['warm_median_ms']} ms, "
              f"load {r['loadavg_1min_before']}->{r['loadavg_1min_after']}", flush=True)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", type=Path, default=KG / "oxigraph")
    ap.add_argument("--files", type=Path, nargs="*", default=DEFAULT_FILES)
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--skip-load", action="store_true")
    ap.add_argument("--set", choices=["all", "rewrites", "all+rewrites"], default="all",
                    help="which queries to time (default: the original set)")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    report = {"engine": f"Oxigraph (pyoxigraph {ox.__version__})", "host": platform.node(), "nproc": os.cpu_count(),
              "cpu": subprocess.run(["sh", "-c", "lscpu | sed -n 's/^Model name: *//p'"],
                                    capture_output=True, text=True).stdout.strip(),
              "date": time.strftime("%Y-%m-%d %H:%M")}
    if not a.skip_load:
        print("loading ...", flush=True)
        la = os.getloadavg()[0]
        report["load"] = load(a.store, a.files)
        report["load"]["loadavg_1min_before_after"] = [round(la, 2), round(os.getloadavg()[0], 2)]
        print(f"  {report['load']['triples']:,} triples in {report['load']['load_seconds']} s, "
              f"store {report['load']['store_bytes'] / 1e9:.2f} GB", flush=True)
    print("querying ...", flush=True)
    report["queries"] = bench(a.store, a.runs, query_set(a.set))
    report["peak_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    if a.json:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
