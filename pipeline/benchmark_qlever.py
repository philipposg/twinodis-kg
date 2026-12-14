"""Second engine for BENCHMARK.md: the same graph and queries in QLever (Docker, pinned image).

Builds a QLever index from the same Turtle files as benchmark_store.py, starts the server on 127.0.0.1 only,
and times every query of benchmark_store.py ("all+rewrites"). QLever caches query results, so its result cache
is cleared before every run; a "cold" run additionally evicts the index files from the OS page cache
(posix_fadvise, as for Oxigraph). Row counts are compared with the Oxigraph report given by --compare.

    python pipeline/benchmark_qlever.py --compare kg_build/bench/oxigraph_v5.json \
        --compare kg_build/bench/oxigraph_rewrites.json --json kg_build/bench/qlever.json
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

from benchmark_store import DEFAULT_FILES, KG, evict_page_cache, query_set

IMAGE = "adfreiburg/qlever:commit-552a205191"  # built 2026-10-27
TOKEN = "twinodis-bench"
PORT = 7019


def docker(*args: str, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], check=True, text=True, **kw)


def build_index(index_dir: Path, files: list[Path], memory: str) -> dict:
    if index_dir.exists():
        subprocess.run(["rm", "-rf", str(index_dir)], check=True)
    index_dir.mkdir(parents=True)
    (index_dir / "settings.json").write_text(json.dumps({"ascii-prefixes-only": False,
                                                         "num-triples-per-batch": 1000000}))
    args = []
    for f in files:
        args += ["-f", f"/data/{f.relative_to(KG)}" if f.is_relative_to(KG) else f"/ontology/{f.name}", "-F", "ttl"]
    t = time.time()
    docker("run", "--rm", "--name", "twinodis-qlever-index", f"--memory={memory}", "--user", f"{os.getuid()}:{os.getgid()}",
           "-v", f"{KG}:/data:ro", "-v", f"{files[0].parent}:/ontology:ro", "-v", f"{index_dir}:/index",
           "-w", "/index", "--entrypoint", "/qlever/qlever-index", IMAGE,
           "-i", "/index/twinodis", "-s", "/index/settings.json", "-p", "false", *args,
           stdout=open(index_dir / "index.log", "w"), stderr=subprocess.STDOUT)
    seconds = time.time() - t
    size = sum(f.stat().st_size for f in index_dir.iterdir() if f.name.startswith("twinodis"))
    return {"index_seconds": round(seconds, 1), "index_bytes": size}


def start_server(index_dir: Path, memory: str) -> None:
    subprocess.run(["docker", "rm", "-f", "twinodis-qlever"], capture_output=True)
    docker("run", "-d", "--name", "twinodis-qlever", f"--memory={memory}", "--user", f"{os.getuid()}:{os.getgid()}",
           "-v", f"{index_dir}:/index", "-w", "/index", "-p", f"127.0.0.1:{PORT}:{PORT}",
           "--entrypoint", "/qlever/qlever-server", IMAGE,
           "-i", "/index/twinodis", "-p", str(PORT), "-a", TOKEN, "-m", "4G", "-c", "2G", "-j", "1",
           stdout=subprocess.DEVNULL)
    for _ in range(300):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/?cmd=stats", timeout=2)
            return
        except Exception:
            time.sleep(1)
    raise SystemExit("QLever server did not come up")


def clear_cache() -> None:
    data = urllib.parse.urlencode({"cmd": "clear-cache-complete", "access-token": TOKEN}).encode()
    urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORT}/", data=data), timeout=60).read()


def run_query(q: str) -> tuple[int | None, float, str | None]:
    data = urllib.parse.urlencode({"query": q}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/", data=data,
                                 headers={"Accept": "application/sparql-results+json"})
    t = time.perf_counter()
    try:
        body = urllib.request.urlopen(req, timeout=1800).read()
    except urllib.error.HTTPError as e:
        return None, time.perf_counter() - t, e.read().decode(errors="replace")[:300]
    seconds = time.perf_counter() - t
    return len(json.loads(body)["results"]["bindings"]), seconds, None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--index-dir", type=Path, default=KG / "qlever")
    ap.add_argument("--memory", default="9g", help="docker --memory for index build and server")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--skip-index", action="store_true")
    ap.add_argument("--compare", type=Path, action="append", default=[])
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    files = [f.resolve() for f in DEFAULT_FILES]
    report = {"engine": f"QLever ({IMAGE})", "nproc": os.cpu_count(), "date": time.strftime("%Y-%m-%d %H:%M")}
    if not a.skip_index:
        la = os.getloadavg()[0]
        report["index"] = build_index(a.index_dir.resolve(), files, a.memory)
        report["index"]["loadavg_1min_before_after"] = [round(la, 2), round(os.getloadavg()[0], 2)]
        print(f"index: {report['index']}", flush=True)
    start_server(a.index_dir.resolve(), a.memory)
    oxi_rows = {}
    for c in a.compare:
        for q in json.loads(c.read_text())["queries"]:
            oxi_rows[q["query"]] = q["rows"]
    out = []
    try:
        for name, q in query_set("all+rewrites").items():
            la = os.getloadavg()[0]
            clear_cache()
            evict_page_cache(a.index_dir.resolve())
            rows, cold, err = run_query(q)
            warm = []
            for _ in range(a.runs if err is None else 0):
                clear_cache()
                warm.append(run_query(q)[1])
            rec = {"query": name, "rows": rows, "oxigraph_rows": oxi_rows.get(name), "cold_ms": round(cold * 1000, 1),
                   "warm_median_ms": round(statistics.median(warm) * 1000, 1) if warm else None,
                   "error": err, "loadavg_1min_before": round(la, 2), "loadavg_1min_after": round(os.getloadavg()[0], 2)}
            rec["rows_match"] = rec["oxigraph_rows"] is None or rows == rec["oxigraph_rows"]
            out.append(rec)
            print(f"  {name}: {rows} rows (oxigraph {rec['oxigraph_rows']}{'' if rec['rows_match'] else ', MISMATCH'}), "
                  f"cold {rec['cold_ms']} ms, warm median {rec['warm_median_ms']} ms"
                  + (f", ERROR {err[:120]}" if err else ""), flush=True)
    finally:
        subprocess.run(["docker", "rm", "-f", "twinodis-qlever"], capture_output=True)
    report["queries"] = out
    if a.json:
        a.json.write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
