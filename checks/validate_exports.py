"""Validate twinodis-attributions/1 exports against schema/twinodis-attributions-1.schema.json (JSON Schema 2020-12).

    python checks/validate_exports.py out/*.json         # exit 0: every file validates

Also checks that the schema itself is valid, that schema/example-minimal.json validates, and that a few broken
variants of the example (feature value present, bad run id, time with a UTC offset, missing margin type) are rejected.
"""
import copy
import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "schema" / "twinodis-attributions-1.schema.json"
EXAMPLE = ROOT / "schema" / "example-minimal.json"


def broken_variants(ex: dict) -> dict[str, dict]:
    out = {}
    v = copy.deepcopy(ex); v["cases"][0]["attributions"][0]["value"] = 3.2; out["feature value (data policy)"] = v
    v = copy.deepcopy(ex); v["run"]["id"] = "Example_Run"; out["run.id not lower case"] = v
    v = copy.deepcopy(ex); v["cases"][0]["reference_time"] = "2023-03-24T12:00:00+02:00"; out["time with offset"] = v
    v = copy.deepcopy(ex); v["cases"][0]["margin"] = "1.0"; out["margin as string"] = v
    v = copy.deepcopy(ex); del v["cases"][0]["attributions"][0]["sources"]; out["sources missing"] = v
    return out


def main(paths: list[str]) -> int:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    val = Draft202012Validator(schema)
    ok = True
    example = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    for p in [EXAMPLE] + [Path(x) for x in paths]:
        doc = example if p == EXAMPLE else json.loads(p.read_text(encoding="utf-8"))
        errors = list(val.iter_errors(doc))
        print(f"{p.name}: {len(doc.get('cases', []))} cases, {len(errors)} schema errors")
        for e in errors[:5]:
            print(f"  {'/'.join(map(str, e.absolute_path))}: {e.message[:150]}")
        ok &= not errors
    for name, doc in broken_variants(example).items():
        if val.is_valid(doc):
            print(f"FAIL: broken example accepted ({name})")
            ok = False
    print("schema check:", "OK" if ok else "FAILED", f"({len(paths)} exports)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
