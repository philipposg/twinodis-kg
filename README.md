# TwinODIS knowledge graph: MFAO-XAI

MFAO-XAI is an OWL ontology and lifting pipeline for weather-station observations and for the
feature attributions of machine-learning forecasts made from them. Each attribution is linked to the
individual `sosa:Observation`s its feature value was computed from, with the lag, reference time,
valid time and lead time of the forecast. The resource contains the ontology, SHACL shapes,
alignments to related vocabularies, SPARQL competency queries, the lifting and validation code, and
a synthetic end-to-end demo.

## Namespaces

| Prefix | IRI | Content |
| :--- | :--- | :--- |
| `mfao:` | `https://w3id.org/twinodis/mfao#` | weather observations, stations, sensors, data quality, forecasts |
| `xai:` | `https://w3id.org/twinodis/xai#` | runs, forecasts, feature influences and their links to observations |
| `shp:` | `https://w3id.org/twinodis/shapes#` | SHACL shapes |
| | `https://w3id.org/twinodis/data/` | instance data (deterministic IRIs) |

The `mfao#` and `xai#` terms are defined in one document, `ontology/meteorology_v1.ttl`
(version 1.6.1, also at `ontology/1.6.1/`; 1.6.0 at `ontology/1.6.0/`). The w3id redirect rules are in `w3id/`; they are requested in
perma-id/w3id.org pull request 7589. Until it is merged, the same files are served at
https://philipposg.github.io/twinodis-kg/ontology/.

## Contents

| Directory | Content |
| :--- | :--- |
| `ontology/` | ontology, SHACL shapes, alignment module and its description, class diagram |
| `queries/` | competency and signature queries (`.rq`) with their descriptions; the question list is `queries/COMPETENCY_QUESTIONS.md` |
| `pipeline/` | station lifting, attribution export and lifting, validation, SPARQL endpoint, benchmarks |
| `demo/`, `tests/` | synthetic demo and its test |
| `schema/` | JSON Schema (2020-12) of the attribution export format `mfao-attributions/1`, with a minimal example |
| `checks/` | CI checks: export schema, SHACL on the demo output with a broken variant, OWL reasoner |
| `docs/` | ontology quality checks (FOOPS!, OOPS!), input checksums, local SPARQL endpoint (`docs/ENDPOINT.md`) |
| `metadata/` | DCAT and VoID description of the release |
| `w3id/` | `.htaccess` and README for `https://w3id.org/twinodis/` |

## Quick start

Python 3.10 or 3.11:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python demo/run_demo.py                  # exits 0 when every check passes
python -m unittest tests.test_demo_fixture
```

The demo generates a fictitious station from a fixed seed, lifts it to SOSA with DQV quality
annotations, fits a logistic model and XGBoost, exports and lifts their attributions, loads
everything into Oxigraph and checks that the SPARQL answers equal pandas answers and
`demo/expected_answers.json`. To validate its output against the shapes:

```bash
python demo/run_demo.py --keep out
python pipeline/validate_kg.py out/*.ttl
```

The CI workflow (`.github/workflows/ci.yml`) also runs these checks on the demo output:

```bash
python checks/validate_exports.py out/*.json   # exports against schema/mfao-attributions-1.schema.json
python checks/shacl_demo.py out                # SHACL on a slice; a broken variant must not conform
python checks/reasoner_check.py                # HermiT (owlready2, needs Java): consistency, unsatisfiable classes
```

See `demo/README.md` for what the fixture covers.

## DWD station instance

`pipeline/dwd_station.py` builds the open-data instance: DWD station 01580 (Geisenheim), calendar year 2023, trained on
January to September and tested on October to December. It downloads three 10-minute products from the DWD Climate Data
Center, lifts the station and the attributions, and compares S1-S3b and D1-D6b with pandas.

```bash
python pipeline/dwd_station.py --raw dwd_raw --out dwd_out
```

Everything specific to the station, including the checksums of the source files, is in
`pipeline/stations/dwd_01580.json`. Source: Deutscher Wetterdienst, CC BY 4.0.

## Data

The Mesochorio attribution layers (16 test-period layers, 14 samples and the example cases of the earlier
ontology paper on this station) are released under CC BY 4.0 as a separate Zenodo record,
[10.5281/zenodo.25364822](https://doi.org/10.5281/zenodo.25364822).
They are `mfao-attributions/1` exports and lift into RDF with `pipeline/bridge_attributions.py`.

The station readings belong to the station owners and are not published here: no station observation graph
and no CSV of readings is included. They are available on request from the authors. A logistic contribution is
an affine function of its reading, w_j (x_j − mean_j), so the layers determine some readings exactly; the
station owners agreed to this release. Anyone who holds the owners' files can regenerate every layer exactly
with the code in `pipeline/` (see `docs/INPUT_CHECKSUMS.md` for the checksums of the input files).

## Citation

F. Gouidis, T. Patkos, R. Dekker, G. Tzagkarakis. MFAO-XAI: A Vocabulary and Lifting Pipeline for
Observation-Linked Forecast Attributions. Submitted to ESWC 2027 (Resources track).
DOI (all versions): [10.5281/zenodo.25349279](https://doi.org/10.5281/zenodo.25349279); release 1.6.0:
[10.5281/zenodo.25349280](https://doi.org/10.5281/zenodo.25349280). See `CITATION.cff`.

## Licence

Copyright 2026 Institute of Computer Science, FORTH.

| Applies to | Licence |
| :--- | :--- |
| code: `pipeline/`, `demo/*.py`, `tests/`, `checks/` | Apache License 2.0 (`LICENSE`) |
| ontology, shapes, queries, documentation and demo data: `ontology/`, `queries/`, `docs/`, `w3id/`, `demo/expected_answers.json`, `schema/`, `metadata/`, the Markdown files | CC BY 4.0 (`LICENSE-CC-BY-4.0`) |

## Acknowledgement

TwinODIS is funded by the European Union's Horizon Europe programme under Grant Agreement
No. 101160009.
