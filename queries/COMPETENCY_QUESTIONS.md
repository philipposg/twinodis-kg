# Competency questions

All questions are developer-written by the TwinODIS developers. None were collected from end users.
Each question has a SPARQL query in this folder. The CQ1-CQ6 templates are in `COMPETENCY_QUERIES.md`.
`rewrites/` holds forms of some queries that both Oxigraph and QLever answer identically.

## Questions with a query

| ID | Question | What the graph contributes | Query |
| :--- | :--- | :--- | :--- |
| D7 | Which run, script and input file (checksum) produced each explained forecast? | PROV-O run, agent and input entity with checksum | `D7_provenance.rq` |
| D8 | Which explanations rest on a station reading that carries a data-quality annotation? | attribution-to-observation link plus DQV | `D8_quality.rq` |
| D9 | For one forecast, which readings (time, value, unit) did the model use, and how much did each contribute? | lags resolved to real instants, QUDT units | `D9_inputs_with_time_and_unit.rq` |
| D10 | Which values at an instant were computed rather than measured, and from which readings? | `prov:wasDerivedFrom` for derived variables | `D10_derived_values.rq` |
| D11 | Where are the stations, how high, how often do they log, and how reliable is the location? | GeoSPARQL WKT, altitude, logging interval, location notes | `D11_station_locations.rq` |
| D12 | For every positive forecast case, which input dominated the logistic prediction and which the XGBoost one? | both models' attributions at the same reference time | `D12_model_disagreement.rq` |
| D12b | In how many of these cases do the two dominant inputs share a physical variable? | features resolved to the station variables they are computed from | `D12b_shared_variable.rq` |
| S1 | Which lag inputs were older than nominal because of logging gaps? | source observation time of each lagged input | `S1_gap_lag_ages.rq` |
| S2 | Which forecasts have a quality-flagged reading among their three largest inputs, and at which rank? | DQV annotation on the source observation, rank of the attribution | `S2_flagged_top3.rq` |
| S3 | D12 over all tasks and horizons, at three levels: same feature, shared variable, shared source observation | attributions, features and source observations across layers | `S3_d12_all_layers.rq`, `S3b_d12_marginals.rq` (chance baseline) |

The paper describes the questions and how the instances answer them. The synthetic demo (`demo/`) checks the
S1-S3 answers against an independent pandas computation and stored expected answers.

## Questions not answerable yet

| Question | Missing |
| :--- | :--- |
| Which heat, frost or drought stress events occurred, and which readings triggered them? | Thresholds and derived stress events are not populated. |
| Which harvests fall in a season during which explanations relied on a given variable, at stations within N km of the farm? | Harvest seasons are not modelled as `time:Interval`s; farm coordinates and GeoSPARQL distance functions are not covered. |
| Which attributions came from a run later found to be invalid? | Needs a run-level "superseded/invalid" annotation. |
