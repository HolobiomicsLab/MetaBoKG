
"""SPARQL query for deduplication helpers."""

from pathlib import Path


from pandas import DataFrame
from rdflib import Graph, URIRef
from rdflib.plugins.sparql.processor import SPARQLResult, prepareQuery

from utils.config import bind_graph, namespaces

SPARQL_CHECK_INDIVIDUAL = prepareQuery(
    """
    SELECT DISTINCT ?o ?oType ?oLabel
    WHERE {
    ?subject a SIO:001043 ;
            SIO:000008 ?o .
    OPTIONAL {
        ?o a ?oType .
        OPTIONAL{?oType rdfs:label ?oLabel}
        }
    }
    """,
    initNs = namespaces
)

SPARQL_CHECK_UAI = prepareQuery(
    """
    SELECT ?uai ?colID ?mzml
    WHERE {
    ?uai a class:UAI ;
            prop:collectionID ?colID ;
            prop:mzml  ?mzml .
    }
    """,
    initNs = namespaces
)

SPARQL_CANONICAL = """
    PREFIX dct: <http://purl.org/dc/terms/>
    PREFIX class: <https://ns.inria.fr/metaboKG/schema/class/>

    SELECT ?title ?type (MIN(STR(?id)) AS ?canonStr)
        WHERE {
        ?uai a class:UAI;
            ?p ?id.
        ?id dct:title ?title ;
           a ?type .
        }
        GROUP BY ?title ?type
    """


SPARQL_DEDUPLICATION = """
    PREFIX dct: <http://purl.org/dc/terms/>
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>

    DELETE {
        ?x ?pIN ?id .
        ?id ?p2 ?o .
    }
    INSERT {
        ?x ?pIN ?id_canon .
    }
    WHERE {
        # duplicates sharing same title and type
        ?uai a class:UAI ;
         ?p ?id .

        # id properties
        ?id dct:title ?title ;
            a ?type .

        # choose canonical node
        {
            SELECT ?title ?type (MIN(STR(?id)) AS ?canonStr)
            WHERE {
                ?uai a class:UAI;
                    ?p ?id.
                ?id dct:title ?title ;
                a ?type .
            }
            GROUP BY ?title ?type
        }
        
        BIND(IRI(?canonStr) AS ?id_canon)
        FILTER(?id != ?id_canon)

        # incoming edges
        ?x ?pIN ?id .

        # delete all triples of duplicate node
        ?id ?p2 ?o .
    }
    """



def sparql_results_to_df(results: SPARQLResult) -> DataFrame:
    """
    Export results from an rdflib SPARQL query into a `pandas.DataFrame`,
    using Python types. See https://github.com/RDFLib/rdflib/issues/1179.
    """

    def replace_uri(value):
        """Replace URI with prefixed notation if possible"""
        if value is None:
            return None
        
        if isinstance(value, URIRef):
            uri_str = value.toPython()
            
            for prefix, namespace in namespaces.items():
                if uri_str.startswith(namespace):
                    suffix = uri_str[len(namespace):]
                    return f"{prefix}:{suffix}"
            
            return uri_str
        
        return value.toPython()
    
    return DataFrame(
        data=([replace_uri(x) for x in row] for row in results),
        columns=[str(x) for x in results.vars]
    )

def load_graph(kg_name) -> Graph:
    """Load reDU and schema TTL files into a single RDFLib graph."""
    graph = Graph()
    ttl_paths = [
        Path(f"mapping/kg/{kg_name}.ttl"),
        *Path("Graph/Schema").glob("*.ttl"),
        #Path("Ontology/ms.nt")
    ]
    for ttl_path in ttl_paths:
        graph.parse(ttl_path, format="turtle")
    
    return graph


def run_query(graph):
    """Execute the query and return the result rows."""
    dataframe = sparql_results_to_df(graph.query(SPARQL_CHECK_UAI))
    #dataframe = sparql_results_to_df(graph.query(SPARQL_CANONICAL))
    
    print(dataframe.to_markdown())

    print('\nUPDATE...')
    graph.update(SPARQL_DEDUPLICATION)

    dataframe = sparql_results_to_df(graph.query(SPARQL_CHECK_UAI))
    print(dataframe.to_markdown())

def save_graph(graph,kg_name):
    kg_path = f"mapping/kg/{kg_name}_dedu.ttl"
    graph = bind_graph(graph)
    graph.serialize(kg_path, format="turtle")
    print(f"RDF graph serialized in {kg_path}")


if __name__ == "__main__":
    kg_name = 'redu_metadata'
    graph = load_graph(kg_name)
    run_query(graph)
    save_graph(graph,kg_name)
