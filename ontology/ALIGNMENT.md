# Alignment of MFAO / XAI with existing ontologies (2026-11-06)

The mappings below come from reading the published
ontology files themselves (term labels, definitions, domains, ranges, axioms), not from the papers.
Machine-readable version: `mfao-align.ttl` (a separate module; `meteorology_v1.ttl` does not import
it, so loading MFAO never pulls in another ontology's axioms).

**Citations** (identifiers checked against registry records):

| Work | Bib key | Record |
| :--- | :--- | :--- |
| WeKG-MF | `yacoubiayadi2022wekgmf` | 10.1007/978-3-031-11609-4_19 |
| ML-Schema | `publio2018mlschema` | arXiv 1807.05351 |
| MEX | `esteves2015mex` | 10.1145/2814864.2814883 |
| Explanation Ontology | `chari2020explanation` | 10.1007/978-3-030-62466-8_15 (describes EO v1, see the EO note below) |
| OntoDM | `panov2008ontodm` | 10.1109/ICDMW.2008.62 |
| DQV | `albertoni2020dqv` | 10.3233/SW-200382 |
| InterpretME | `chudasama2025interpretme` | 10.3233/SW-233511 (Semantic Web, 2024) |
| Le, Abel, Laforge 2026 | `le2026incremental` | arXiv 2610.36820 (under review) |

**EO version.** The mappings use EO **v3** (`Ontologies/v3/explanation-ontology.owl`). The namespace PURL
`https://purl.org/heals/eo` serves **v2**, where the attribution-method class is `eo:FeatureRelevanceMethods`
(plural); v3 renamed it `eo:FeatureRelevanceMethod`. Both checked in the files (2026-11-11). The module maps
to both.

## Sources (fetched 2026-11-06, raw files from GitHub)

| Ontology | Namespace | File (repository, last commit touching it) |
| :--- | :--- | :--- |
| WeKG-MF weather model | `http://ns.inria.fr/meteo/ontology/` (`weo:`), properties `http://ns.inria.fr/meteo/vocab/weatherproperty/` (`wevp:`) | `Wimmics/WeKG-MF` `meteo/weather-dataset-model/weatherdataset-model.ttl`, `features-properties-vocabulaire.ttl` (f43eb2ca90, 2023-07-21) |
| ML-Schema | `http://www.w3.org/ns/mls#` (`mls:`) | `ML-Schema/core` `MLSchema.ttl` (4e1d902925, 2020-12-22) |
| MEX 1.0.2 | `http://mex.aksw.org/mex-core#`, `mex-perf#` | `mexplatform/mex-vocabulary` `vocabulary/mexcore.ttl`, `mexperf.ttl` (c2070360bd / ad18760d1c, 2016-05) |
| Explanation Ontology (EO) v3 | `https://purl.org/heals/eo#` (`eo:`) | `tetherless-world/explanation-ontology` `Ontologies/v3/explanation-ontology.owl` (1e56ce7f6b, 2024-06-08) |
| OntoDM-core | `http://www.ontodm.com/OntoDM-core/` (`ontodm:`) | `panovp/ontodm-core` `OntoDM.owl` (9f0973f9eb, 2024-03-04; OWL/XML) |

Relation symbols: **=** same meaning (`skos:exactMatch`), **≈** close, scope differs
(`skos:closeMatch`), **~** related, different kind of thing (`skos:relatedMatch`), **—** no counterpart.

## 1. Weather core (compared with WeKG-MF; SOSA/SSN, OWL-Time, GeoSPARQL, QUDT are reused directly)

| MFAO | WeKG-MF | Rel. | Notes |
| :--- | :--- | :---: | :--- |
| `mfao:WeatherStation` | `weo:WeatherStation` | ≈ | Same superclasses (`sosa:Platform`, `geosparql:Feature`), but WeKG's class is labelled "Meteo France Synop Weather Station" and ours are Davis stations, so not `exactMatch` (which is transitive). |
| `mfao:MeteorologicalObservation` (⊑ `sosa:Observation`) | `weo:MeteorologicalObservation` | ≈ | WeKG defines it (`owl:equivalentClass`) as an observation with exactly one `weo:WeatherProperty` and one `weo:MeteorologicalFeature` of interest. Ours is only a subclass; our data satisfies their restriction (one property, FOI `ex:air`), but our variables are not typed as `weo:WeatherProperty`. |
| `mfao:MeteorologicalVariable` (⊑ `sosa:ObservableProperty`) | `weo:WeatherProperty` | ≈ | WeKG requires exactly one `ssn:isPropertyOf` a meteorological feature (air, wind, ...). MFAO variables carry no feature. |
| `mfao:Temperature` | `wevp:airTemperature` | = | Air temperature; units differ (we lift °C, WeKG declares K as applicable unit). |
| `mfao:Humidity` | `wevp:airRelativeHumidity` | = | Relative humidity, %. |
| `mfao:DewPoint` | `wevp:dewPointTemperature` | = | Ours is computed by the console (`prov:wasDerivedFrom` temperature and humidity). |
| `mfao:AtmosphericPressure` | `wevp:seaLevelPressure` / `wevp:stationPressure` | ~ | Not decided: Davis consoles usually report sea-level-reduced pressure, but the reduction setting of our loggers is not verified (the median pressure at one station is suspiciously high). |
| `mfao:WindSpeed` | `wevp:windAverageSpeed` | ≈ | WeKG: 10-min mean (m/s). Ours: logger average over the record interval, assumed km/h (unverified). |
| `mfao:Precipitation` | `wevp:precipitationAmount` | ≈ | WeKG: amount over N hours; ours: amount per record (5 or 10 min). |
| `mfao:PrecipitationRate` | — | — | No counterpart. Ours is the peak tip-interval rate (`docs/NOTE_RAIN_RATE_SPIKES.md`). |
| `mfao:loggingInterval` (sensor → `xsd:duration`) | `weo:Interval10m`, `Interval3h`, ... | ~ | WeKG types aggregation intervals as OWL-Time durations; ours states the logger cadence on the sensor. |
| `mfao:MeteorologicalForecast`, `referenceTime`, `validTime`, `leadTime` | — | — | WeKG-MF holds observations only. |
| `mfao:AgriculturalImpact`, `impactsCrop`, `cropVariety`, `hasImpactValue` | — | — | No agricultural module in WeKG-MF. |
| Quality: `dqv:QualityAnnotation` on observations | — | — | Reused from W3C DQV. |

## 2. Explanations and model runs (compared with ML-Schema, MEX, EO, OntoDM)

| MFAO / XAI | ML-Schema | MEX | EO v3 | OntoDM-core | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`xai:FeatureInfluence`**: one feature's signed contribution to one prediction | — | — | — (`eo:FeatureImportances` is an *Explanation Modality*, i.e. a presentation form, not a value-carrying node) | — | **No counterpart.** The gap this module fills. |
| All influences of one forecast (no class yet) | — | — | ≈ `eo:LocalExplanation` (⊑ `eo:ModelExplanationOutput` ⊑ `eo:SystemRecommendation`) | — | We could type each explained forecast's explanation as `eo:LocalExplanation`. |
| `xai:contributionValue` | — | — | — (EO's only datatype property is `eo:isInternal`) | — | |
| `xai:hasLag` | — | — | — | — | No ontology models lagged features. |
| `xai:hasFeature` (→ observable property) | ~ `mls:Feature` (a data item: a column) | ~ `mexcore:Feature` | — | ~ `ontodm:` feature specification (OntoDM_000298) | Those model the *feature* (input column); ours points at the *physical variable* the feature is computed from. The feature itself is only a literal (`xai:featureName`); feature nodes are a planned extension. |
| `xai:refersToObservation` (→ `sosa:Observation`) | — | — | — | — | **No counterpart**: links an attribution to the source reading it was computed from (generic analogue: `prov:wasDerivedFrom`). |
| `xai:attributionMethod` (literal) | ~ `mls:Algorithm` / `mls:Implementation` | ~ `mexalgo:Algorithm` | ≈ `eo:FeatureRelevanceMethod` (v3, ⊑ `eo:ExplanationMethod`) / `eo:FeatureRelevanceMethods` (v2, served at the PURL) | — | Ours is a string; typing the method as an `eo:FeatureRelevanceMethod` individual is a cheap improvement. |
| `xai:predictionScore` / `predictedValue` / `actualValue` | — | ≈ `mexperf:predictedValue` / `mexperf:realValue` (domain `ExamplePerformanceMeasure`, range string) | — | — | MEX records them per example, as strings. |
| `mfao:MeteorologicalForecast` (one prediction, with reference/valid/lead time) | — | ~ `mexcore:FactPrediction` | ~ `eo:SystemRecommendation` | — | None models forecast time semantics (reference vs valid time, lead time). |
| Model run (`prov:Activity`, e.g. `…/data/xai/e013/run`) | = `mls:Run` | ≈ `mexcore:ExecutionSingle` (MEX declares `Execution` ⊑ `prov:Activity`, but its `prov:` prefix is `http://www.w3.org/ns/prov-o#`, not PROV-O's `http://www.w3.org/ns/prov#`, so the axiom does not reach PROV) | — | ≈ `ontodm:` predictive model execution (OntoDM_000309) | We use PROV-O only; `mls:Run` fits directly. |
| Script (`prov:SoftwareAgent`, e.g. `…/data/xai/script/scripts%2Fe013_xai_local_cases.py`) | ≈ `mls:Implementation` | — (`mex-algo` has `Algorithm`, no implementation class) | — | — | |
| The trained model | `mls:Model` | `mexcore:Model` | — | `ontodm:` predictive model (OntoDM_000036) | **Gap on our side**: the model is not a node; the run produces explanations directly. |
| Input data (`prov:used` the cleaned CSV) | ≈ `mls:hasInput` → `mls:Dataset` | `mexcore:Dataset` | — | ~ feature-based time-series prediction dataset (OntoDM_794067) | |

## 3. Attribution nodes defined in papers (not in the vocabularies above)

Two papers define per-prediction attribution nodes; neither publishes them in a vocabulary checked in
section 2. The passages were checked against the published texts.

| | InterpretME (`chudasama2025interpretme`) | Le et al. 2026 (`le2026incremental`) | This work |
| :--- | :--- | :--- | :--- |
| Attribution stored as RDF | yes: LIME feature weights per target entity (`intr:hasInterpretedFeature`, `intr:hasFeatureWeight`) | yes: TreeSHAP values as `FeatureAttribution` nodes | yes: `xai:FeatureInfluence` |
| Link target | input-KG entity (`owl:sameAs`) | time-stamped `RawRecord`s through `PredictionFeature` / `EvidenceItem` | the individual `sosa:Observation`s, one per source record |
| Lagged inputs of a forecast | no (no lag or time in the text) | no (aggregates per learner and checkpoint) | yes (`xai:hasLag`, one link per lagged record) |
| Every prediction | per target entity | only alerts above a threshold | for one configuration: E046 precipitation, k = 1, strict, logistic: **all 24,513 reference times of the test period (1 January to 20 June 2023, 171 days) x all 23 features** (563,799 attributions, 661,851 links to observations); E013: 9 selected cases with their top 5 attributions |
| Time model | none | timestamps on records | OWL-Time reference, valid and lead time |
| Standard sensing vocabulary | no SOSA | no SOSA | SOSA/SSN |

An ontology audit also finds a numeric per-feature attribution
term in XMLPO; not mapped here. ML-Schema has no `mls:Run rdfs:subClassOf prov:Activity` axiom: typing our runs as both is our own alignment.

## Summary

1. **Weather core**: MFAO and WeKG-MF follow the same SOSA/SSN + GeoSPARQL + OWL-Time pattern, and
   five of our seven variables have an exact (3) or close (2) WeKG property. The new parts are the
   data-quality annotations, logging-interval metadata, forecast time semantics, and the agricultural
   module.
2. **Explanations**: none of EO, ML-Schema, MEX or OntoDM-core has a class for a single feature
   attribution carrying a value, a lag and a link to the source observation. Two papers do define
   attribution nodes (section 3), so the claim is limited to three points: lagged inputs
   of a forecast, attributions for every prediction of a test period (true for one configuration, E046
   precipitation k = 1 logistic, 2023 test period of 171 days; not yet for other configurations), and SOSA observations with reference,
   valid and lead time. EO describes explanation
   types and presentation; ML-Schema, MEX and OntoDM describe runs, models, datasets and features.
   `xai:FeatureInfluence` + `xai:refersToObservation` sit between them, and can be combined with
   `mls:Run` and `eo:LocalExplanation` instead of replacing them.
3. **Our own gaps** shown by the comparison: no node for the trained model, features only as
   literals, the attribution method as a string, and pressure not yet pinned to station vs sea-level.

Sections 1-2 are about the files listed above; section 3 rests on the paper texts.
