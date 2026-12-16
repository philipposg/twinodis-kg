"""Shared helpers for lifting weather-station tables into SOSA/OWL-Time/QUDT RDF.

Every station mapper (map_mesochorio_to_rdf.py, map_generic_weather.py,
map_papadogiannaki_meteo.py) goes through `lift_station_frame`, so all stations get
the same structure:

    <station>  a mfao:WeatherStation, sosa:Platform ; sosa:hosts <sensor> ;
               geosparql:hasGeometry <geom> ; geo:alt "300"^^xsd:decimal .   # when known
    <geom>     a geosparql:Geometry ; geosparql:asWKT "POINT(25.20 35.00)"^^geosparql:wktLiteral .
    <sensor>   a sosa:Sensor ; sosa:isHostedBy <station> ; sosa:observes mfao:Temperature, ... ;
               mfao:loggingInterval "PT10M"^^xsd:duration .              # measured from the data
    <air>      a sosa:FeatureOfInterest .                                # near-surface air at the station
    <obs>      a sosa:Observation, mfao:MeteorologicalObservation ;
               sosa:madeBySensor <sensor> ;
               sosa:hasFeatureOfInterest <air> ;
               sosa:observedProperty mfao:Temperature ;     # an individual, see meteorology_v1.ttl
               sosa:hasSimpleResult "20.4"^^xsd:decimal ;
               qudt:hasUnit unit:DEG_C ;
               sosa:phenomenonTime <instant> .
    <instant>  a time:Instant ; time:inXSDDateTimeStamp "2014-12-02T15:30:00+02:00"^^xsd:dateTimeStamp ;
               time:inXSDDateTime "2014-12-02T15:30:00+02:00"^^xsd:dateTime .
    (Same instant twice: the stamp is what OWL-Time requires; the plain xsd:dateTime copy, although
    OWL-Time 2020 marks time:inXSDDateTime deprecated, lets engines without xsd:dateTimeStamp support,
    e.g. QLever, use date functions and typed filters. Author decision 2026-11-11.)

Dew point is computed by the station console from temperature and humidity, not measured;
its observations carry prov:wasDerivedFrom the temperature and humidity observations at
the same instant (when those are present).

IRIs are deterministic (`observation_iri`, `instant_iri`), so other graphs, such as the
XAI explanations, can point at an observation without loading the station graph.

Timestamps carry an explicit local offset, never "Z": the loggers record local clock
time with daylight saving (see `davis_local_offset`).

Turtle is written with plain string formatting rather than rdflib serialisation so
that the full archive (~450k rows) can be lifted without holding it in memory.
"""
from __future__ import annotations

import hashlib
import json
import os
import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
# Mappers write here unless --out-dir is given. In a git worktree whose pipeline/*.ttl
# are symlinks into another checkout, pass --out-dir (e.g. kg_build/) so that the other
# checkout's files are not overwritten.
DEFAULT_OUT_DIR = Path(__file__).resolve().parent
CLEAN_CSV = REPO_ROOT / "outputs" / "weather_clean_full.csv"

DATA_BASE = "https://w3id.org/twinodis/data/"

# Station-specific constants (source file and MD5, variables, plausible ranges, clock convention) live in a station
# configuration file, so that another station (DWD, the synthetic demo) only needs its own file
# Format: twinodis-station/1, see stations/crete_davis.json.
STATIONS_DIR = Path(__file__).resolve().parent / "stations"
DEFAULT_STATION_CONFIG = STATIONS_DIR / "crete_davis.json"
STATION_CONFIG_FORMAT = "twinodis-station/1"
CLOCKS = ("local-eu-dst", "utc")


def load_station_config(path: Path | None = None) -> dict:
    """Read and check a station configuration file (default: the Crete Davis stations)."""
    path = Path(path or DEFAULT_STATION_CONFIG)
    cfg = json.loads(path.read_text(encoding="utf-8"))
    if cfg.get("config") != STATION_CONFIG_FORMAT:
        raise ValueError(f"{path}: config is {cfg.get('config')!r}, expected {STATION_CONFIG_FORMAT!r}")
    if cfg["time"]["clock"] not in CLOCKS:
        raise ValueError(f"{path}: time.clock {cfg['time']['clock']!r} not one of {CLOCKS}")
    cfg["variables"] = {c: tuple(v) for c, v in cfg["variables"].items()}
    cfg["plausible"] = {c: tuple(v) for c, v in cfg.get("plausible", {}).items()}
    cfg["derived_from"] = {c: tuple(v) for c, v in cfg.get("derived_from", {}).items()}
    cfg["path"] = str(path)
    return cfg


STATION = load_station_config()
CLEAN_CSV_MD5 = STATION["source"]["md5"]

# column -> (IRI stem, MFAO observable property, QUDT unit), from the station configuration
VARIABLES = STATION["variables"]
DEFAULT_VARIABLES = tuple(VARIABLES)
# Physically plausible range per column (inclusive; None = open). Values outside are logger
# sentinels that the cleaning step missed (e.g. dew points and temperatures far below anything
# physically possible at the station); they are not
# lifted and are counted in the mapper's report. Rain rate has no upper bound here: the
# extreme spikes come from two bucket tips a fraction of a second apart; SHACL flags them (shapes.ttl).
PLAUSIBLE = STATION["plausible"]

# Rain rates above this (mm/h) are kept as recorded and get a dqv:QualityAnnotation (shapes.ttl warns
# at the same threshold; mechanism in stations/crete_davis.json, quality.note). The annotations are a separate,
# publishable layer: written to <output stem>_quality.ttl, IRI =
# observation IRI + "_qa", pointing at the observation IRI, so they attach to a graph rebuilt from the
# owners' files. Their text quotes no reading (data policy).
# Threshold and note come from the station configuration ("quality"); a station without that key gets no annotations.
RAIN_RATE_SPIKE = STATION.get("quality", {}).get("rain_rate_spike")
QUALITY_NOTE = STATION.get("quality", {}).get("note")
QUALITY_PREFIXES = """@prefix dqv: <http://www.w3.org/ns/dqv#> .
@prefix oa: <http://www.w3.org/ns/oa#> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

"""


def quality_path(output_ttl: Path) -> Path:
    """Sidecar file for the quality-annotation layer of a station output."""
    return output_ttl.with_name(output_ttl.stem + "_quality.ttl")

# Derived variables: column -> columns it is computed from at the same instant.
DERIVED_FROM = STATION["derived_from"]

# The cleaned CSV as one shared provenance entity: station datasets derive from it and
# experiment runs use it.
CLEAN_CSV_IRI = f"<{STATION['source']['iri']}>"

PREFIXES = """@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix sosa: <http://www.w3.org/ns/sosa/> .
@prefix time: <http://www.w3.org/2006/time#> .
@prefix qudt: <http://qudt.org/schema/qudt/> .
@prefix unit: <http://qudt.org/vocab/unit/> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix geosparql: <http://www.opengis.net/ont/geosparql#> .
@prefix geo: <http://www.w3.org/2003/01/geo/wgs84_pos#> .
@prefix mfao: <https://w3id.org/twinodis/mfao#> .
@prefix ex: <{base}> .

"""


def station_ns(station_id: str) -> str:
    return f"{DATA_BASE}{station_id}/"


def time_key(ts: pd.Timestamp) -> str:
    return ts.strftime("%Y%m%dT%H%M")


def instant_iri(station_id: str, ts: pd.Timestamp) -> str:
    return f"<{station_ns(station_id)}t_{time_key(ts)}>"


def observation_iri(station_id: str, column: str, ts: pd.Timestamp, variables: dict | None = None) -> str:
    return f"<{station_ns(station_id)}obs_{(variables or VARIABLES)[column][0]}_{time_key(ts)}>"


def logging_interval(ts: pd.Series) -> str | None:
    """Median gap between records as an xsd:duration ("PT10M"), or None if undefined."""
    gaps = ts.sort_values().diff().dropna()
    if gaps.empty:
        return None
    minutes = gaps.median().total_seconds() / 60
    return f"PT{minutes:g}M"


def _last_sunday(year: int, month: int) -> pd.Timestamp:
    last = pd.Timestamp(year=year, month=month, day=31)
    return last - pd.Timedelta(days=(last.weekday() + 1) % 7)


def davis_local_offset(ts: pd.Series) -> pd.Series:
    """UTC offset ("+02:00" / "+03:00") for naive local logger timestamps.

    On the last Sunday of March every logger jumps from 02:00 to 03:00 local: Mesochorio
    (2015-2023) goes 01:50 -> 03:00, the March-May 2023 logger 01:55 -> 03:00, Roymata
    (2024) 02:00 -> 03:05. A record stamped exactly 02:00 is the last winter-time one
    (Roymata: 02:00+02:00 = 00:00Z, then 03:05+03:00 = 00:05Z), so summer time starts
    strictly after 02:00. The repeated autumn hour is absent from the data, so the
    01:00-01:59 slot on the last Sunday of October is assigned summer time (at most
    one hour per year can be off by 60 minutes).
    """
    years = ts.dt.year
    start = years.map(lambda y: _last_sunday(y, 3) + pd.Timedelta(hours=2))
    end = years.map(lambda y: _last_sunday(y, 10) + pd.Timedelta(hours=2))
    summer = (ts > start) & (ts < end)
    return pd.Series(np.where(summer, "+03:00", "+02:00"), index=ts.index)


def ambiguous_local(ts: pd.Series, time_cfg: dict | None = None) -> pd.Series:
    """True for naive logger times in the repeated autumn slot (01:00-01:59 local on the last Sunday of October)
    of a "local-eu-dst" clock; always False for a "utc" clock. local_offsets reads such times as summer time."""
    t = time_cfg or STATION["time"]
    if t["clock"] == "utc":
        return pd.Series(False, index=ts.index)
    end = ts.dt.year.map(lambda y: _last_sunday(y, 10) + pd.Timedelta(hours=2))
    return (ts >= end - pd.Timedelta(hours=1)) & (ts < end)


def local_offsets(ts: pd.Series, time_cfg: dict | None = None) -> pd.Series:
    """UTC offset per naive logger timestamp, by the clock convention of a station configuration.

    "local-eu-dst": the Davis rule of davis_local_offset (the Crete configuration's offsets and switch time are
    the ones that function implements; a configuration with other values is refused rather than silently mapped).
    Ambiguous autumn slot: "first" = summer time, the only resolution implemented; data with both occurrences
    of the repeated hour would collide on one instant IRI, which lift_station_frame refuses as duplicate
    timestamps. "utc": the logger clock is UTC, offset "+00:00" (e.g. DWD 10-minute data since 2000)."""
    t = time_cfg or STATION["time"]
    if t["clock"] == "utc":
        return pd.Series("+00:00", index=ts.index)
    expected = {"standard_offset": "+02:00", "summer_offset": "+03:00", "switch_local": "02:00", "ambiguous": "first"}
    other = {k: t.get(k) for k, v in expected.items() if t.get(k) != v}
    if other:
        raise ValueError(f"local-eu-dst clock with {other} is not implemented (implemented: {expected})")
    return davis_local_offset(ts)


def xsd_timestamps(ts: pd.Series, time_cfg: dict | None = None) -> pd.Series:
    """Naive logger timestamps -> xsd:dateTimeStamp lexical forms with offset."""
    return ts.dt.strftime("%Y-%m-%dT%H:%M:%S") + local_offsets(ts, time_cfg)


def generation_time() -> str:
    """prov:generatedAtTime of a lifted file: now (UTC), or the time given by SOURCE_DATE_EPOCH (seconds since the
    epoch, the reproducible-builds convention), so a re-lift can be compared with the published file byte for byte."""
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    t = dt.datetime.fromtimestamp(int(epoch), dt.timezone.utc) if epoch else dt.datetime.now(dt.timezone.utc)
    return t.isoformat(timespec="seconds")


def lit(text) -> str:
    """Turtle string literal ("..."), escaped so that free text from a station configuration or an export (labels,
    notes, the licence attribution) cannot break the file: backslash, quote, newline, carriage return."""
    return '"' + (str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
                  .replace("\r", "\\r")) + '"'


def iri_ref(iri: str) -> str:
    """<iri>, refusing characters that Turtle does not allow in an IRI reference."""
    if not iri or any(c in iri for c in '<>"{}|^`\\') or any(ord(c) <= 0x20 for c in iri):
        raise ValueError(f"not a usable IRI: {iri!r}")
    return f"<{iri}>"


def decimal_lexical(value: float) -> str:
    return np.format_float_positional(float(value), trim="-")


def file_md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_clean_station(source_file: str, csv_path: Path = CLEAN_CSV) -> pd.DataFrame:
    """Rows of one station from the canonical cleaned CSV used by every experiment."""
    md5 = file_md5(csv_path)
    if md5 != CLEAN_CSV_MD5:
        print(f"WARNING: {csv_path} md5 {md5} != expected {CLEAN_CSV_MD5}")
    cols = ["source_file", "timestamp", *VARIABLES]
    df = pd.read_csv(csv_path, usecols=cols)
    df = df[df["source_file"] == source_file].copy()
    if df.empty:
        raise SystemExit(f"No rows for source_file={source_file!r} in {csv_path}")
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    return df


def lift_station_frame(
    df: pd.DataFrame,
    output_ttl: Path,
    station_id: str,
    station_label: str,
    source_description: str,
    source_md5: str,
    variables=None,
    limit: int | None = None,
    source_iri: str | None = None,
    wkt: str | None = None,
    altitude_m: float | None = None,
    location_note: str | None = None,
    sensor_note: str | None = None,
    config: dict | None = None,
) -> dict:
    """Write one station's observations as Turtle. `df` needs a naive `timestamp`
    column plus the columns named in `variables`. Returns counts for reporting.

    `source_iri`: IRI of the source file entity (CLEAN_CSV_IRI for the cleaned CSV); the
    station dataset is prov:wasDerivedFrom it. `wkt`/`altitude_m`: station location
    (WKT in CRS84, lon lat order); `location_note` says where it comes from.
    `sensor_note`: data-quality remark attached to the sensor. `config`: station configuration
    (load_station_config); default the Crete Davis stations. `variables`: default all of its variables."""
    cfg = config or STATION
    var_map, plausible, derived = cfg["variables"], cfg["plausible"], cfg["derived_from"]
    codes = [float(c) for c in cfg.get("missing_values", [])]  # source codes for "no value" (e.g. DWD -999)
    spike = cfg.get("quality", {}).get("rain_rate_spike")  # None: no rain-rate quality rule for this station
    # after_outage: annotate the first reading of a variable after one or more slots without a lifted value
    after_outage = bool(cfg.get("quality", {}).get("after_outage"))
    note = cfg.get("quality", {}).get("note", "")
    variables = tuple(variables or var_map)
    unknown = set(variables) - set(var_map)
    if unknown:
        raise ValueError(f"Unknown variables: {sorted(unknown)}")

    df = df.dropna(subset=["timestamp"]).sort_values("timestamp")
    dupes = int(df["timestamp"].duplicated().sum())
    if dupes:
        raise ValueError(f"{station_id}: {dupes} duplicate timestamps; deduplicate first")
    interval = logging_interval(df["timestamp"])  # from the full frame, before --limit
    if limit:
        df = df.head(limit)

    stamps = xsd_timestamps(df["timestamp"], cfg["time"])
    keys = df["timestamp"].dt.strftime("%Y%m%dT%H%M")
    counts = {"rows": len(df), "observations": 0, "missing_values": {v: 0 for v in variables},
              "implausible_values": {v: 0 for v in variables}, "quality_annotations": 0}
    flagged: list[str] = []  # observation IRIs that get a quality annotation
    now = generation_time()
    props = ", ".join(f"mfao:{var_map[v][1]}" for v in variables)

    with open(output_ttl, "w", encoding="utf-8") as f:
        f.write(PREFIXES.format(base=station_ns(station_id)))

        station = [f'ex:station a mfao:WeatherStation, sosa:Platform', f'rdfs:label {lit(station_label)}',
                   'sosa:hosts ex:sensor']
        if wkt:
            station.append("geosparql:hasGeometry ex:geometry")
        if altitude_m is not None:
            station.append(f'geo:alt "{decimal_lexical(altitude_m)}"^^xsd:decimal')
        if location_note:
            station.append(f'rdfs:comment {lit(location_note)}')
        f.write(" ;\n    ".join(station) + " .\n\n")
        if wkt:
            f.write(f'ex:geometry a geosparql:Geometry ;\n'
                    f'    geosparql:asWKT "{wkt}"^^geosparql:wktLiteral .\n\n')

        sensor = ['ex:sensor a sosa:Sensor', f'rdfs:label {lit(station_label + " weather sensor suite")}',
                  'sosa:isHostedBy ex:station', f'sosa:observes {props}']
        if interval:
            sensor.append(f'mfao:loggingInterval "{interval}"^^xsd:duration')
        if sensor_note:
            sensor.append(f'rdfs:comment {lit(sensor_note)}')
        f.write(" ;\n    ".join(sensor) + " .\n\n")

        f.write(f'ex:air a sosa:FeatureOfInterest ;\n'
                f'    rdfs:label {lit("Near-surface air at " + station_label)} .\n\n')

        dataset = ['ex:dataset a prov:Entity', f'rdfs:label {lit("Observation triples for " + station_label)}',
                   f'dcterms:source {lit(source_description)}', f'dcterms:identifier "md5:{source_md5}"',
                   f'prov:generatedAtTime "{now}"^^xsd:dateTime']
        licence = cfg.get("licence")  # open stations: licence IRI and the attribution string the licence asks for
        lic_po = ([f'dcterms:license {iri_ref(licence["id"])}',
                   f'dcterms:bibliographicCitation {lit(licence["attribution"])}'] if licence else [])
        lic = "".join(f" ;\n    {po}" for po in lic_po)
        dataset += lic_po
        if source_iri:
            dataset.append(f"prov:wasDerivedFrom {source_iri}")
            f.write(f'{source_iri} a prov:Entity ;\n'
                    f'    rdfs:label {lit(source_description.split(" (")[0])} ;\n'
                    f'    dcterms:identifier "md5:{source_md5}"{lic} .\n\n')
        f.write(" ;\n    ".join(dataset) + " .\n\n")

        values = {}
        for v in variables:
            arr = df[v].to_numpy(dtype=float, copy=True)
            if codes:
                arr[np.isin(arr, codes)] = np.nan
            lo, hi = plausible.get(v, (None, None))
            bad = (~np.isnan(arr)) & (((arr < lo) if lo is not None else False) |
                                      ((arr > hi) if hi is not None else False))
            counts["missing_values"][v] = int(np.isnan(arr).sum())
            counts["implausible_values"][v] = int(bad.sum())
            arr[bad] = np.nan
            values[v] = arr
        prev_ok = {}  # per variable: the slot one logging interval earlier exists and has a lifted value
        if after_outage:
            if not interval:
                raise ValueError(f"{station_id}: after_outage needs a regular logging interval")
            step = pd.Timedelta(interval)
            contiguous = np.r_[False, (df["timestamp"].diff().iloc[1:] == step).to_numpy()]
            for v in variables:
                prev_ok[v] = contiguous & np.r_[False, ~np.isnan(values[v][:-1])]
                prev_ok[v][0] = True  # window start: no earlier slot to judge, not an outage
        for i, (key, stamp) in enumerate(zip(keys, stamps)):
            t_id = f"ex:t_{key}"
            f.write(f'{t_id} a time:Instant ;\n'
                    f'    time:inXSDDateTimeStamp "{stamp}"^^xsd:dateTimeStamp ;\n'
                    f'    time:inXSDDateTime "{stamp}"^^xsd:dateTime .\n\n')
            for var in variables:
                val = values[var][i]
                if np.isnan(val):  # missing or implausible (counted above)
                    continue
                stem, prop, unit = var_map[var]
                obs = (f'ex:obs_{stem}_{key} a sosa:Observation, mfao:MeteorologicalObservation ;\n'
                       f'    sosa:madeBySensor ex:sensor ;\n'
                       f'    sosa:hasFeatureOfInterest ex:air ;\n'
                       f'    sosa:observedProperty mfao:{prop} ;\n'
                       f'    sosa:hasSimpleResult "{decimal_lexical(val)}"^^xsd:decimal ;\n'
                       f'    qudt:hasUnit unit:{unit} ;\n'
                       f'    sosa:phenomenonTime {t_id}')
                sources = [f"ex:obs_{var_map[s][0]}_{key}" for s in derived.get(var, ())
                           if s in values and not np.isnan(values[s][i])]
                if sources:
                    obs += f' ;\n    prov:wasDerivedFrom {", ".join(sources)}'
                if (spike is not None and var == "rain_rate" and val > spike) or (after_outage and not prev_ok[var][i]):
                    flagged.append(f"{station_ns(station_id)}obs_{stem}_{key}")
                f.write(obs + " .\n\n")
                counts["observations"] += 1

    qpath = quality_path(output_ttl)
    with open(qpath, "w", encoding="utf-8") as q:
        q.write(QUALITY_PREFIXES)
        q.write(f'<{station_ns(station_id)}quality> a prov:Entity ;\n'
                f'    rdfs:label {lit("Quality annotations for " + station_label)} ;\n'
                f'    prov:wasDerivedFrom <{station_ns(station_id)}dataset> .\n\n')
        for o in flagged:
            q.write(f"<{o}> dqv:hasQualityAnnotation <{o}_qa> .\n"
                    f"<{o}_qa> a dqv:QualityAnnotation ;\n"
                    f"    oa:hasTarget <{o}> ;\n"
                    f"    oa:motivatedBy dqv:qualityAssessment ;\n"
                    f'    oa:bodyValue {lit(note)} ;\n'
                    f"    prov:wasDerivedFrom <{station_ns(station_id)}dataset> .\n\n")
    counts["quality_annotations"] = len(flagged)
    print(f"{station_id}: {counts['rows']} timestamps, {counts['observations']} observations "
          f"-> {output_ttl}")
    skipped = {k: v for k, v in counts["missing_values"].items() if v}
    if skipped:
        print(f"{station_id}: missing values skipped (not lifted): {skipped}")
    if counts["quality_annotations"]:
        print(f"{station_id}: {counts['quality_annotations']} readings annotated by the quality rule -> {qpath}")
    implausible = {k: v for k, v in counts["implausible_values"].items() if v}
    if implausible:
        print(f"{station_id}: implausible values skipped (not lifted; see the configuration's plausible ranges): {implausible}")
    return counts


def add_out_dir_arg(parser) -> None:
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR,
                        help=f"Directory for the output TTL (default: {DEFAULT_OUT_DIR.name}/).")


def out_path(out_dir: Path, name: str) -> Path:
    """`out_dir / name`, creating the directory. Refuses to write through a symlink, which
    would silently overwrite the file in whichever checkout the link points to."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / name
    if path.is_symlink():
        raise SystemExit(f"{path} is a symlink to {path.resolve()}; refusing to overwrite it. "
                         f"Use --out-dir to write somewhere else.")
    return path


def cli_variables(arg: str | None):
    if not arg:
        return DEFAULT_VARIABLES
    if arg == "all":
        return tuple(VARIABLES)
    return tuple(a.strip() for a in arg.split(","))
