# SPARQL Competency Queries

**Developer-written** (not collected from end users; the question list for D7-D12 and the signature questions S1-S3 is described in the paper; the `.rq` files in this folder hold the queries). This document provides a list of SPARQL queries, ranging from simple to complex, that cover different facets of the underlying Twinodis Knowledge Graph. These can be used as templates by end-users to explore the data and write their own queries.

## Query 1: Simple Direct Data Retrieval
**Goal:** Retrieve a direct list of a particular type of data (in this case, Agricultural Impact events representing harvests).

```sparql
PREFIX mfao: <https://w3id.org/twinodis/mfao#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

SELECT ?impact ?crop ?value ?variety
WHERE {
  ?impact a mfao:AgriculturalImpact ;
          mfao:impactsCrop ?crop ;
          mfao:hasImpactValue ?value .
  OPTIONAL { ?impact rdfs:comment ?variety }
}
LIMIT 10
```

## Query 2: Utilizing Metadata (Time & Location)
**Goal:** Retrieve data alongside its associated metadata. Here, we fetch instances of agricultural impacts and utilize the OWL-Time ontology to extract their valid timestamps.

```sparql
PREFIX mfao: <https://w3id.org/twinodis/mfao#>
PREFIX time: <http://www.w3.org/2006/time#>

SELECT ?impact ?val ?date
WHERE {
  ?impact a mfao:AgriculturalImpact ;
          mfao:hasImpactValue ?val ;
          mfao:validTime ?timeObj .
  ?timeObj time:inXSDDateTimeStamp ?date .
}
LIMIT 10
```

## Query 3: Deep Exploration (XAI Influences)
**Goal:** Explore the XAI explanations by filtering for highly influential features used by the foundation models.

```sparql
PREFIX xai: <https://w3id.org/twinodis/xai#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

# Top-10 attributions first (subquery), then their case labels: same answer as joining
# everything and sorting, but the sort runs before the joins (0.4 s vs 18 s on the full graph).
SELECT ?caseLabel ?feature ?contribution
WHERE {
    { SELECT ?inf ?feature ?contribution WHERE {
        ?inf xai:contributionValue ?contribution ;
             xai:hasFeature ?feature .
        FILTER(ABS(?contribution) > 5)
      } ORDER BY DESC(ABS(?contribution)) LIMIT 10 }
    ?inf a xai:FeatureInfluence ;
         xai:influences ?case .
    ?case rdfs:label ?caseLabel .
}
ORDER BY DESC(ABS(?contribution))
```

## Query 4: Complex Data Fusion (Cross-Domain Join)
**Goal:** Join Agricultural Impacts, model forecasts and XAI explanations: for each harvest, count the humidity attributions in explanations of forecasts from the same or preceding calendar year, and average them. This demonstrates a cross-domain join; with 9 explained cases (all in 2023) and 9 harvests it is not evidence of a correlation.

```sparql
PREFIX xai: <https://w3id.org/twinodis/xai#>
PREFIX mfao: <https://w3id.org/twinodis/mfao#>
PREFIX time: <http://www.w3.org/2006/time#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>

SELECT ?harvest ?hDate ?harvestVal (COUNT(?inf) AS ?humidityInfluences) (AVG(?cVal) AS ?meanHumidityContribution)
WHERE {
    ?harvest a mfao:AgriculturalImpact ;
             mfao:hasImpactValue ?harvestVal ;
             mfao:validTime/time:inXSDDateTimeStamp ?hStamp .
    ?case a mfao:MeteorologicalForecast ;
          mfao:validTime/time:inXSDDateTimeStamp ?cStamp .
    ?inf a xai:FeatureInfluence ;
         xai:influences ?case ;
         xai:hasFeature mfao:Humidity ;
         xai:contributionValue ?cVal .
    # cast: rdflib has no comparison/YEAR() support for xsd:dateTimeStamp
    BIND(xsd:dateTime(STR(?hStamp)) AS ?hDate)
    BIND(xsd:dateTime(STR(?cStamp)) AS ?cDate)
    FILTER(?cDate < ?hDate && YEAR(?hDate) - YEAR(?cDate) <= 1)
}
GROUP BY ?harvest ?hDate ?harvestVal
ORDER BY ?hDate
```

## Query 5: Negative Evidence Mining (XAI Penalties)
**Goal:** Find specific instances where a feature *reduced* the likelihood of a prediction (negative attribution).

```sparql
PREFIX xai: <https://w3id.org/twinodis/xai#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

# The 10 most negative attributions first (subquery), then their case labels.
SELECT ?caseLabel ?feature ?contribution
WHERE {
    { SELECT ?inf ?feature ?contribution WHERE {
        ?inf xai:contributionValue ?contribution ;
             xai:hasFeature ?feature .
        FILTER(?contribution < 0)
      } ORDER BY ASC(?contribution) LIMIT 10 }
    ?inf a xai:FeatureInfluence ;
         xai:influences ?case .
    ?case rdfs:label ?caseLabel .
}
ORDER BY ASC(?contribution)
```

## Query 6: Feature Analytics (Aggregation)
**Goal:** Summarize the average importance (absolute contribution) of each feature across the entire dataset to rank feature importance globally.

```sparql
PREFIX xai: <https://w3id.org/twinodis/xai#>

SELECT ?feature (AVG(ABS(?contribution)) AS ?avg_abs_contribution) (COUNT(?case) AS ?occurrences)
WHERE {
    ?inf a xai:FeatureInfluence ;
         xai:influences ?case ;
         xai:hasFeature ?feature ;
         xai:contributionValue ?contribution .
}
GROUP BY ?feature
ORDER BY DESC(?avg_abs_contribution)
LIMIT 10
```
