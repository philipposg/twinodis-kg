"""Lift attribution exports (format twinodis-attributions/1) into xai:FeatureInfluence triples.

Each file is one run (model x task x horizon). Every IRI is a
function of the run id, the reference time and the feature name, so re-lifting the same export gives
the same graph (check_iri_determinism.py). Each attribution links with xai:refersToObservation to the
station observations listed in its `sources`, using the IRIs of station_lifting.py; no station data is
read and no reading is copied into this layer.

Station-specific constants (variables, source file and MD5, clock convention) come from a station configuration
file (--station-config, default stations/crete_davis.json); nothing here is specific to one station.

Vocabulary 1.6.0:
  run       a xai:AttributionRun (a prov:Activity) with typed metadata (xai:target, xai:horizonSteps,
            xai:labelRule, ...) and xai:usedMethod -> the method;
  method    a xai:AttributionMethod (a prov:Plan) with xai:isAdditive and xai:outputScale; the literal
            xai:attributionMethod on each influence stays for existing queries;
  export    xai:decimalPlaces (rounding of the contributions);
  forecast  xai:baseValue, and xai:predictionMargin when the export carries the margin;
  feature   a xai:Feature node per run and feature name; each influence points to it with xai:ofFeature
            (xai:featureName, xai:hasFeature, xai:hasLag are kept on the influence as well);
  masked    xai:maskedObservation (a subproperty of xai:refersToObservation) for an input masked before fitting.

    python pipeline/bridge_attributions.py exports/*.json --out-dir kg_build
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import quote

import pandas as pd

from station_lifting import (STATION, add_out_dir_arg, ambiguous_local, decimal_lexical, file_md5, instant_iri, iri_ref, lit,
                             load_station_config, local_offsets, observation_iri, out_path, xsd_timestamps)

FORMAT = "twinodis-attributions/1"
XAI_DATA = "https://w3id.org/twinodis/data/xai/"
DEFAULT_DECIMALS = 9  # format twinodis-attributions/1: the exporter rounds contributions, scores and base values to 9
RUN_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
PREFIXES = """@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix time: <http://www.w3.org/2006/time#> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix xai: <https://w3id.org/twinodis/xai#> .
@prefix mfao: <https://w3id.org/twinodis/mfao#> .

"""


DECIMAL = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")


def dec(x: float) -> str:
    """xsd:decimal literal. Positional notation only: Python's repr writes small values as "2.7e-05",
    which is not a valid xsd:decimal (SPARQL engines then fail on ABS/MAX/AVG over it)."""
    lexical = decimal_lexical(x)
    if lexical.endswith("."):
        lexical = lexical[:-1]
    if not DECIMAL.match(lexical):
        raise ValueError(f"not an xsd:decimal lexical form: {lexical!r} ({x!r})")
    if len(lexical.partition(".")[2]) > 18:
        # Oxigraph's xsd:decimal holds 18 fractional digits; longer literals (an unrounded float64 such as
        # 1.1102230246251565e-16 written positionally) made ABS(?c) = MAX(ABS(?c)) fail silently there, so the
        # demo fixture lost dominant inputs. The exporter rounds to 9 decimals.
        raise ValueError(f"more than 18 fractional digits: {lexical!r}; round the export (9 decimals)")
    return f'"{lexical}"^^xsd:decimal'


def dbl(x: float) -> str:
    """xsd:double literal, for values such as an additivity gap of 8.9e-16 that have no short decimal form."""
    return f'"{float(x)!r}"^^xsd:double'


def timestamp_literal(text: str) -> str:
    """'2026-11-02 04:03:19' (run.started, clock of the machine that ran it, no offset) -> xsd:dateTime."""
    return f'"{pd.Timestamp(text).strftime("%Y-%m-%dT%H:%M:%S")}"^^xsd:dateTime'


def time_key(ts: pd.Timestamp) -> str:
    return ts.strftime("%Y%m%dT%H%M")


def lead_minutes(ref: pd.Timestamp, valid: pd.Timestamp, time_cfg: dict | None = None) -> float:
    """Elapsed minutes between two naive logger times, using the UTC offsets the instants carry
    (station_lifting.local_offsets). Across the spring DST jump the naive difference is 60 minutes too long.
    Autumn: a time in the repeated slot (01:00-01:59 local on the last Sunday of October) is read as its first
    occurrence, summer time, as the instants are; lift() counts and annotates such forecasts (ambiguous_time)."""
    offsets = local_offsets(pd.Series([ref, valid]), time_cfg)
    minutes = [int(o[0] + "1") * (int(o[1:3]) * 60 + int(o[4:6])) for o in offsets]
    utc = [t - pd.Timedelta(minutes=m) for t, m in zip((ref, valid), minutes)]
    return (utc[1] - utc[0]).total_seconds() / 60


def check(export: dict, path: Path, config: dict | None = None) -> None:
    variables = (config or STATION)["variables"]
    if export.get("format") != FORMAT:
        raise SystemExit(f"{path}: format is {export.get('format')!r}, expected {FORMAT!r}")
    run = export["run"]
    if not RUN_ID.match(run["id"]):
        raise SystemExit(f"{path}: run.id {run['id']!r} must be lower case letters, digits and '-'")
    seen = set()
    for c in export["cases"]:
        key = time_key(pd.Timestamp(c["reference_time"]))
        if key in seen:
            raise SystemExit(f"{path}: two cases with reference time {c['reference_time']}")
        seen.add(key)
        names = [a["feature"] for a in c["attributions"]]
        if len(names) != len(set(names)):
            raise SystemExit(f"{path}: duplicate feature in case {c['reference_time']}")
        for a in c["attributions"]:
            for s in a["sources"]:
                if s["column"] not in variables:
                    raise SystemExit(f"{path}: unknown source column {s['column']!r} ({a['feature']})")
            if "value" in a:
                raise SystemExit(f"{path}: attributions must not carry feature values (data policy)")


def run_metadata(run: dict) -> list[str]:
    """Typed run metadata (vocabulary 1.6.0); replaces the 'key: value' rdfs:comment strings of 1.5.0."""
    out = [f"xai:modelFamily {lit(run['model'])}", f"xai:task {lit(run['task'])}",
           f'xai:horizonSteps "{int(run["horizon_steps"])}"^^xsd:integer']
    strings = {"target": "xai:target", "train": "xai:trainingPeriod", "test": "xai:testPeriod",
               "label_rule": "xai:labelRule", "info_set": "xai:informationSet", "feature_set": "xai:featureSet",
               "cases": "xai:caseSelection", "git_sha": "xai:sourceCommit", "harness_commit": "xai:harnessCommit"}
    out += [f"{prop} {lit(run[k])}" for k, prop in strings.items() if run.get(k) is not None]
    for k, prop in (("metrics_ap", "xai:reportedAveragePrecision"), ("reproduced_ap", "xai:reproducedAveragePrecision")):
        if run.get(k) is not None:
            out.append(f"{prop} {dec(run[k])}")
    if run.get("additivity_max_gap") is not None:
        out.append(f"xai:additivityMaxGap {dbl(run['additivity_max_gap'])}")
    if run.get("started"):
        out.append(f"prov:startedAtTime {timestamp_literal(run['started'])}")
    return out


def method_iri(method: dict) -> str:
    return f"<{XAI_DATA}method/{quote(method['id'], safe='')}>"


def lift(exports: list[tuple[Path, dict]], output_ttl: Path, source: tuple[str, str, str] | None = None,
         config: dict | None = None) -> dict:
    """Write the attribution layers of `exports` to `output_ttl`. `config`: station configuration
    (station_lifting.load_station_config; default the Crete stations). `source` = (IRI, label, MD5) of the station
    data the runs used; default the configuration's source. Every export's run.data_md5 must match it
    (demo/run_demo.py passes its own synthetic series)."""
    cfg = config or STATION
    variables, time_cfg = cfg["variables"], cfg["time"]
    src_iri, src_label, src_md5 = source or (f"<{cfg['source']['iri']}>", cfg["source"]["label"], cfg["source"]["md5"])
    counts = {"runs": 0, "forecasts": 0, "attributions": 0, "observation_links": 0, "unlinked": 0, "lead_differs": 0,
              "ambiguous_time": 0, "masked_links": 0, "with_margin": 0}
    with open(output_ttl, "w", encoding="utf-8") as f:
        f.write(PREFIXES)
        md5s = {e["run"].get("data_md5") for _, e in exports} - {None}
        if md5s - {src_md5}:
            raise SystemExit(f"exports were run on data with MD5 {sorted(md5s)}, not {src_label} {src_md5}")
        licence = cfg.get("licence")  # open stations: the source's licence and attribution string
        lic = (f" ;\n    dcterms:license {iri_ref(licence['id'])} ;\n    dcterms:bibliographicCitation "
               f"{lit(licence['attribution'])}") if licence else ""
        f.write(f"{src_iri} a prov:Entity ;\n    rdfs:label {lit(src_label)} ;\n"
                f"    dcterms:identifier \"md5:{src_md5}\"{lic} .\n\n")
        written_instants: set[str] = set()
        written_methods: dict[str, dict] = {}
        for path, ex in sorted(exports, key=lambda e: e[1]["run"]["id"]):
            run, method = ex["run"], ex["method"]
            station = run["station"]
            base = f"{XAI_DATA}{run['id']}/"
            run_iri, export_iri, m_iri = f"<{base}run>", f"<{base}export>", method_iri(method)
            method_key = {k: v for k, v in method.items() if k != "decimals"}  # decimals belong to the export
            if m_iri not in written_methods:
                m = [f"{m_iri} a xai:AttributionMethod, prov:Plan", f"rdfs:label {lit(method['label'])}",
                     f"dcterms:identifier {lit(method['id'])}"]
                if method.get("additive") is not None:
                    m.append(f'xai:isAdditive "{str(bool(method["additive"])).lower()}"^^xsd:boolean')
                if method.get("scale"):
                    m.append(f"xai:outputScale {lit(method['scale'])}")
                f.write(" ;\n    ".join(m) + " .\n\n")
                written_methods[m_iri] = method_key
            elif written_methods[m_iri] != method_key:
                raise SystemExit(f"{path}: method {method['id']!r} differs from an earlier export's: "
                                 f"{method} vs {written_methods[m_iri]}")
            agent_iri = f"<{XAI_DATA}script/{quote(run['script'], safe='')}>"
            f.write(f"{agent_iri} a prov:SoftwareAgent ;\n    rdfs:label {lit(run['script'])} .\n\n")
            run_label = (f"{run['experiment']}: {run['model']}, {run['task']}, horizon {run['horizon_steps']} "
                         f"records, information set {run.get('info_set', 'n/a')}")
            run_triples = [f"{run_iri} a xai:AttributionRun, prov:Activity",
                           f"rdfs:label {lit(run_label)}",
                           f"dcterms:identifier {lit(run['id'])}",
                           f"prov:wasAssociatedWith {agent_iri}",
                           f"xai:usedMethod {m_iri}"]
            if run.get("data_md5"):
                run_triples.append(f"prov:used {src_iri}")
            run_triples += run_metadata(run)
            f.write(" ;\n    ".join(run_triples) + " .\n\n")
            decimals = int(method.get("decimals", DEFAULT_DECIMALS))
            f.write(f"{export_iri} a prov:Entity ;\n    rdfs:label {lit('attribution export of run ' + run['id'])} ;\n"
                    f"    dcterms:source {lit(path.name)} ;\n    dcterms:identifier {lit('md5:' + file_md5(path))} ;\n"
                    f'    xai:decimalPlaces "{decimals}"^^xsd:integer ;\n'
                    f"    prov:wasGeneratedBy {run_iri} .\n\n")
            counts["runs"] += 1

            # feature nodes: one per run and feature name (a feature's sources and lag are fixed within a run)
            features: dict[str, dict] = {}
            for c in ex["cases"]:
                for a in c["attributions"]:
                    sig = {"vars": sorted({variables[s["column"]][1] for s in a["sources"]}),
                           "lag": (a["sources"][0].get("lag_records") if len(a["sources"]) == 1 else None)}
                    if features.setdefault(a["feature"], sig) != sig:
                        raise SystemExit(f"{path}: feature {a['feature']!r} changes its sources between cases")
            for name, sig in sorted(features.items()):
                node = [f"<{base}feature/{quote(name, safe='')}> a xai:Feature", f"xai:featureName {lit(name)}"]
                node += [f"xai:hasFeature mfao:{v}" for v in sig["vars"]]
                if sig["lag"] is not None:
                    node.append(f'xai:hasLag "{int(sig["lag"])}"^^xsd:integer')
                f.write(" ;\n    ".join(node) + " .\n\n")

            for c in sorted(ex["cases"], key=lambda c: pd.Timestamp(c["reference_time"])):
                ref, valid = pd.Timestamp(c["reference_time"]), pd.Timestamp(c["valid_time"])
                for ts in (ref, valid):
                    iri = instant_iri(station, ts)
                    if iri not in written_instants:
                        stamp = xsd_timestamps(pd.Series([ts]), time_cfg).iloc[0]
                        f.write(f'{iri} a time:Instant ;\n    time:inXSDDateTimeStamp "{stamp}"^^xsd:dateTimeStamp ;\n'
                                f'    time:inXSDDateTime "{stamp}"^^xsd:dateTime .\n\n')
                        written_instants.add(iri)
                case_iri = f"<{base}forecast_{time_key(ref)}>"
                lead = lead_minutes(ref, valid, time_cfg)
                nominal = 10 * run["horizon_steps"]
                case = [f"{case_iri} a mfao:MeteorologicalForecast",
                        f"rdfs:label {lit('Explanation for ' + c.get('selection', 'case') + ' at ' + str(ref))}",
                        f"mfao:referenceTime {instant_iri(station, ref)}",
                        f"mfao:validTime {instant_iri(station, valid)}",
                        f'mfao:leadTime [ a time:Duration ; time:numericDuration "{lead:g}"^^xsd:decimal ; time:unitType time:unitMinute ]',
                        f"xai:predictionScore {dec(c['score'])}",
                        f'xai:predictedValue "{int(c["predicted"])}"^^xsd:integer']
                if c.get("actual") is not None:
                    case.append(f'xai:actualValue "{int(c["actual"])}"^^xsd:integer')
                if c.get("base_value") is not None:
                    case.append(f"xai:baseValue {dec(c['base_value'])}")
                if c.get("margin") is not None:
                    case.append(f"xai:predictionMargin {dec(c['margin'])}")
                    counts["with_margin"] += 1
                if lead != nominal:
                    counts["lead_differs"] += 1
                    case.append("rdfs:comment " + lit(f"lead time {lead:g} min differs from the nominal {nominal} min "
                                                      f"(horizon {run['horizon_steps']} records): the label record is "
                                                      f"the one the run's label rule selects, and the elapsed time "
                                                      f"accounts for the UTC offsets of both instants"))
                if ambiguous_local(pd.Series([ref, valid]), time_cfg).any():
                    counts["ambiguous_time"] += 1
                    case.append("rdfs:comment " + lit("the reference or valid time lies in the repeated autumn hour; "
                                                      "it is read as its first occurrence (summer time)"))
                case += [f"prov:wasGeneratedBy {run_iri}", f"prov:wasDerivedFrom {export_iri}"]
                f.write(" ;\n    ".join(case) + " .\n\n")
                counts["forecasts"] += 1

                for a in sorted(c["attributions"], key=lambda a: a["feature"]):
                    q = quote(a["feature"], safe="")
                    inf = [f"<{base}forecast_{time_key(ref)}/{q}> a xai:FeatureInfluence",
                           f"xai:influences {case_iri}",
                           f"xai:ofFeature <{base}feature/{q}>",
                           f"xai:featureName {lit(a['feature'])}",
                           f"xai:contributionValue {dec(a['contribution'])}",
                           f"xai:attributionMethod {lit(method['label'])}",
                           f"prov:wasGeneratedBy {run_iri}"]
                    sig = features[a["feature"]]
                    inf += [f"xai:hasFeature mfao:{v}" for v in sig["vars"]]
                    if sig["lag"] is not None:
                        inf.append(f'xai:hasLag "{int(sig["lag"])}"^^xsd:integer')
                    links = sorted({observation_iri(station, s["column"], pd.Timestamp(s["time"]), variables)
                                    for s in a["sources"]})
                    masked = sorted({observation_iri(station, s["column"], pd.Timestamp(s["time"]), variables)
                                     for s in a["sources"] if s.get("masked")})
                    for s_ in a["sources"]:
                        if s_.get("masked"):
                            inf.append("rdfs:comment " + lit(f"input {s_['column']} at {s_['time']} was masked before "
                                                             f"fitting ({s_['masked']}); the linked observation is the "
                                                             f"original reading"))
                    inf += [f"xai:refersToObservation {o}" for o in links]
                    inf += [f"xai:maskedObservation {o}" for o in masked]
                    counts["observation_links"] += len(links)
                    counts["masked_links"] += len(masked)
                    counts["unlinked"] += not links
                    f.write(" ;\n    ".join(inf) + " .\n\n")
                    counts["attributions"] += 1
    print(f"{output_ttl}: {counts}")
    return counts


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("exports", nargs="+", type=Path)
    ap.add_argument("--out", default="xai_attributions_mapped.ttl", help="Output file name inside --out-dir.")
    ap.add_argument("--station-config", type=Path, default=None,
                    help="Station configuration (twinodis-station/1); default stations/crete_davis.json.")
    add_out_dir_arg(ap)
    a = ap.parse_args()
    cfg = load_station_config(a.station_config)
    exports = []
    for p in a.exports:
        ex = json.loads(p.read_text(encoding="utf-8"))
        check(ex, p, cfg)
        exports.append((p, ex))
    ids = [e["run"]["id"] for _, e in exports]
    if len(ids) != len(set(ids)):
        raise SystemExit(f"duplicate run ids: {ids}")
    lift(exports, out_path(a.out_dir, a.out), config=cfg)


if __name__ == "__main__":
    main()
