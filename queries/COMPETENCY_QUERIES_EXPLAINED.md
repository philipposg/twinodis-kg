# Competency Queries: Detailed Explanations & Column Outputs

This document serves as a companion to the SPARQL queries available in the Twinodis Knowledge Graph Explorer, explaining the mechanical goal of each query and defining exactly what the returned columns represent.

---

## 1. Simple Direct Data Retrieval
**What it does in detail:** 
This query acts as a basic "SELECT *" for a specific domain. It filters the Knowledge Graph for entities explicitly typed as `mfao:AgriculturalImpact`. It traces the relationships to find out which crop was impacted and the numerical value of that impact. It also uses an `OPTIONAL` block to fetch human-readable text comments (like crop varieties) without omitting rows that lack them.

**Result Columns:**
*   `impact`: The unique URI identifying the specific agricultural event (e.g., `ex:harvest_20231230_fuerte`).
*   `crop`: The URI of the specific crop type involved (e.g., `mfao:AvocadoCrop`).
*   `value`: The numerical measurement of the impact (e.g., the harvest yield in kg).
*   `variety`: *(Optional)* A string literal containing extra context, such as the crop variety ("Fuerte").

---

## 2. Utilizing Metadata (Time & Location)
**What it does in detail:**
This query demonstrates how domain data is enriched with standardized metadata. It traverses from the agricultural impact to its `mfao:validTime` node, and then utilizes the W3C `OWL-Time` ontology (`time:inXSDDateTimeStamp`) to extract the exact standardized machine-readable timestamp.

**Result Columns:**
*   `impact`: The unique URI of the agricultural impact event.
*   `val`: The numerical value of the impact.
*   `date`: The ISO-8601 standardized datetime string of when the event occurred (e.g., `2023-12-30T00:00:00Z`).

---

## 3. Deep Exploration (XAI Influences)
**What it does in detail:**
This query dives into the Machine Learning (XAI) domain. It retrieves instances of `xai:FeatureInfluence` (feature attribution values; the method is recorded in `xai:attributionMethod`; the current E013 values are standardised value × logistic-regression coefficient, not SHAP). To cut through the noise, it applies a `FILTER(ABS(?contribution) > 5)` to isolate only the features that had a highly dominant positive or negative effect on the model's prediction.

**Result Columns:**
*   `caseLabel`: The human-readable name of the specific model prediction/forecast being explained.
*   `feature`: The URI of the meteorological feature that influenced the model (e.g., `mfao:Humidity`).
*   `contribution`: The raw numerical attribution score (logit units for E013).

---

## 4. Complex Data Fusion (Cross-Domain Join)
**What it does in detail:**
This query joins three domains: Agriculture, model forecasts, and ML Explainability. For each harvest it collects the `mfao:Humidity` attributions from explained forecasts whose valid time falls before the harvest, in the same or the preceding calendar year, and reports how many there are and their mean contribution.

Two implementation details:
* The timestamps are `xsd:dateTimeStamp`, which rdflib cannot compare or pass to `YEAR()`; the query casts them with `xsd:dateTime(STR(?stamp))` first. (Virtuoso does not need the cast but accepts it.)
* An earlier version matched only on the year string (`SUBSTR(STR(?date),1,4)`) and returned every 2023 forecast paired with the single 2023 harvest, a cartesian product that looked like a correlation.

**How to read the result:** with the current data (9 explained forecasts, all January–June 2023) every harvest up to 2024 sees the same 18 humidity attributions, so the per-harvest numbers are identical. The query shows that the join works. It is not evidence that humidity reliance relates to yield; that would need explanations spanning several seasons.

**Result Columns:**
*   `harvest`: The harvest event.
*   `hDate`: The harvest date.
*   `harvestVal`: The harvested weight (kg).
*   `humidityInfluences`: Number of humidity attributions in the window.
*   `meanHumidityContribution`: Their mean signed contribution.

---

## 5. Negative Evidence Mining (XAI Penalties)
**What it does in detail:**
Instead of looking for features that caused a prediction, this query looks for features that *prevented* one. It filters the XAI explanations for negative contributions (`< 0`), identifying instances where a specific weather condition actively reduced the likelihood of the model's target outcome (e.g., rain).

**Result Columns:**
*   `caseLabel`: The label of the forecast being analyzed.
*   `feature`: The URI of the weather feature that penalized the prediction.
*   `contribution`: The negative numerical score (e.g., `-3.14`).

---

## 6. Feature Analytics (Aggregation)
**What it does in detail:**
This query performs graph analytics rather than raw data retrieval. It groups all XAI influences by their feature type (`GROUP BY ?feature`), calculates the average of their absolute contribution scores (`AVG(ABS())`), and counts their occurrences. This effectively ranks all meteorological features by their global importance to the model.

**Result Columns:**
*   `feature`: The URI of the meteorological feature being aggregated.
*   `avg_abs_contribution`: The calculated mean of the absolute contribution scores for this feature across the entire dataset.
*   `occurrences`: The total number of predictions this feature was involved in.
