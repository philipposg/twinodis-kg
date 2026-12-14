from rdflib import Graph
import os

def run_sparql_queries():
    g = Graph()
    
    here = os.path.dirname(os.path.abspath(__file__))
    files_to_load = [os.path.join(here, "..", "ontology", "meteorology_v1.ttl")] + [os.path.join(here, f) for f in (
        "agri_impact_mapped.ttl",
        "xai_explanations_mapped.ttl",
    )]
    
    print("Loading Knowledge Graph...")
    for f in files_to_load:
        if os.path.exists(f):
            g.parse(f, format="turtle")
    
    # Query 1: Top Feature Influences
    print("\n--- Insight 1: Top Semantic Influences ---")
    q1 = """
    PREFIX xai: <https://w3id.org/twinodis/xai#>
    PREFIX mfao: <https://w3id.org/twinodis/mfao#>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    
    SELECT ?caseLabel ?feature ?contribution ?lag
    WHERE {
        ?inf a xai:FeatureInfluence ;
             xai:influences ?case ;
             xai:hasFeature ?feature ;
             xai:contributionValue ?contribution ;
             xai:hasLag ?lag .
        ?case rdfs:label ?caseLabel .
        FILTER(ABS(?contribution) > 5)
    }
    ORDER BY DESC(ABS(?contribution))
    LIMIT 10
    """
    for row in g.query(q1):
        print(f"Prediction: {row.caseLabel} | Feature: {row.feature} | Contribution: {row.contribution}")

    # Query 2: Cross-Domain link (humidity influences preceding each harvest)
    print("\n--- Insight 2: Humidity influences preceding each harvest ---")
    q2 = """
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
    """
    for row in g.query(q2):
        print(f"Harvest {row.harvestVal} kg on {row.hDate} | {row.humidityInfluences} humidity influences "
              f"(mean contribution {float(row.meanHumidityContribution):.3f}) in the same or preceding year")

if __name__ == "__main__":
    run_sparql_queries()
