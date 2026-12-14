from rdflib import Graph, RDFS, OWL, Namespace
from rdflib.namespace import RDF

def generate_mermaid_ontology(ttl_path):
    g = Graph()
    g.parse(ttl_path, format="turtle")
    
    # Prefix mapping
    prefixes = {
        "mfao": "https://w3id.org/twinodis/mfao#",
        "sosa": "http://www.w3.org/ns/sosa/",
        "time": "http://www.w3.org/2006/time#"
    }
    
    def shorten(uri):
        for p, u in prefixes.items():
            if str(uri).startswith(u):
                return f"{p}:{str(uri).replace(u, '')}"
        return str(uri).split('#')[-1].split('/')[-1]

    mermaid = ["classDiagram"]
    
    # Extract Classes and Subclasses
    classes = set()
    for s in g.subjects(RDF.type, OWL.Class):
        classes.add(s)
    for s in g.subjects(RDF.type, RDFS.Class):
        classes.add(s)

    for c in classes:
        c_name = shorten(c)
        mermaid.append(f"    class {c_name.replace(':', '_')} {{")
        mermaid.append(f"    }}")
        
        for parent in g.objects(c, RDFS.subClassOf):
            if isinstance(parent, URIRef): # Ignore anonymous restrictions for now
                mermaid.append(f"    {shorten(parent).replace(':', '_')} <|-- {c_name.replace(':', '_')}")

    # Extract Object Properties as relationships
    for prop in g.subjects(RDF.type, OWL.ObjectProperty):
        p_name = shorten(prop)
        domain = list(g.objects(prop, RDFS.domain))
        rng = list(g.objects(prop, RDFS.range))
        
        if domain and rng:
            d_name = shorten(domain[0]).replace(':', '_')
            r_name = shorten(rng[0]).replace(':', '_')
            mermaid.append(f"    {d_name} --> {r_name} : {p_name}")

    print("\n".join(mermaid))

from rdflib import URIRef
if __name__ == "__main__":
    generate_mermaid_ontology("ontology/meteorology_v1.ttl")
