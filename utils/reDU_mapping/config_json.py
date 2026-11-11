import json
from rdflib import Graph


def json_for_config(folder, g: Graph | None = None):
    """Write {folder}/mapped.json from the named individuals of `g` (default: parse {folder}/kg.ttl)."""
    if g is None:
        TTL_PATH = f"{folder}/kg.ttl"
        g = Graph()
        g.parse(TTL_PATH, format="turtle")

    query = """
    PREFIX owl:  <http://www.w3.org/2002/07/owl#>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    PREFIX CHEBI: <http://purl.obolibrary.org/obo/CHEBI_>

    SELECT ?uri ?label WHERE {
        ?uri a owl:NamedIndividual ;
            rdfs:label ?label .
        #FILTER NOT EXISTS { 
        #    ?uri a  CHEBI:46787
        #}
    }
    ORDER BY ?label
    """

    result = {}

    for row in g.query(query):
        result[str(row.label)] = str(row.uri)

    print(json.dumps(result, indent=2, ensure_ascii=False))
    OUTPUT_PATH = f"{folder}/mapped.json"
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    print(f"\nSaved to {OUTPUT_PATH}")

if __name__ == "__main__":
    folder = "utils/reDU_mapping/organism"
    json_for_config(folder)
