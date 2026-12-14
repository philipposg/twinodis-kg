"""SHACL-validate full station archives by splitting them into independent chunks.

pyshacl holds the data graph in memory, and the full Mesochorio archive (~25 M triples) does
not fit. Every shape in shapes.ttl is SHACL Core and looks only at a node and its direct
neighbours, and a station file is a header (prefixes, dataset, platform, sensor, geometry)
followed by one group per timestamp (a time:Instant block, then that instant's observation
blocks). Validating header + a run of whole timestamp groups therefore gives the same results
for those nodes as validating the whole file; chunk results are summed. The header nodes are
validated in every chunk, so their results are counted once (from the first chunk).

    python pipeline/validate_kg_full.py --workers 8 --json full.json kg_build/roymata_mapped.ttl ...

Cross-file links (attribution -> observation) are not checked here; validate the XAI file
together with the observations it refers to with validate_kg.py.
"""
import argparse
import json
import tempfile
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from validate_kg import run

GROUP_START = "ex:t_"


def split_file(path: Path, tmp: Path, groups_per_chunk: int) -> list[Path]:
    """Write header + groups_per_chunk timestamp groups per chunk file; return the chunk paths."""
    header: list[str] = []
    chunks: list[Path] = []
    buf: list[str] = []
    groups = 0
    in_header = True
    block: list[str] = []

    def flush():
        nonlocal buf, groups
        if buf:
            p = tmp / f"{path.stem}_{len(chunks):04d}.ttl"
            p.write_text("".join(header) + "".join(buf), encoding="utf-8")
            chunks.append(p)
        buf, groups = [], 0

    def end_block():
        nonlocal in_header, groups, block
        if not block:
            return
        if block[0].startswith(GROUP_START):
            in_header = False
            if groups == groups_per_chunk:
                flush()
            groups += 1
        (header if in_header else buf).extend(block + ["\n"])
        block = []

    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                block.append(line)
            else:
                end_block()
    end_block()
    flush()
    return chunks


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--groups", type=int, default=3000, help="Timestamp groups per chunk.")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()

    summary = {}
    t0 = time.time()
    for path in args.files:
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            chunks = split_file(path, Path(tmp), args.groups)
            # Header-only results (station, sensor, geometry) repeat in every chunk: count chunk 0 alone
            # for them by validating the header separately and subtracting it from the other chunks.
            header_only = Path(tmp) / "header.ttl"
            header_only.write_text(chunks[0].read_text(encoding="utf-8").split(f"\n{GROUP_START}", 1)[0] + "\n",
                                   encoding="utf-8")
            header_res = {(r["shape"], r["severity"]): r["count"] for r in run([header_only])["results"]}
            counts, examples, triples, conforms = Counter(), {}, 0, True
            with ProcessPoolExecutor(args.workers) as pool:
                futs = {pool.submit(run, [c]): i for i, c in enumerate(chunks)}
                for fut in as_completed(futs):
                    res = fut.result()
                    triples += res["triples"]
                    conforms &= res["conforms"]
                    for r in res["results"]:
                        key = (r["shape"], r["severity"])
                        n = r["count"] - (header_res.get(key, 0) if futs[fut] else 0)
                        if n:
                            counts[key] += n
                            examples.setdefault(key, r["example"])
        summary[str(path)] = {
            "chunks": len(chunks), "triples_incl_repeated_header_and_ontology": triples, "conforms": conforms,
            "results": [{"shape": k[0], "severity": k[1], "count": n, "example": examples[k]}
                        for k, n in sorted(counts.items())]}
        print(f"{path}: {len(chunks)} chunks, conforms={conforms}, {time.time() - t0:.0f} s")
        for r in summary[str(path)]["results"]:
            print(f"  {r['count']:7d}  {r['severity']:9s}  {r['shape']}  -- {r['example'][:100]}")
    if args.json:
        args.json.write_text(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
