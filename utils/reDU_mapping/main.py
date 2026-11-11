import os
import morph_kgc
import pandas as pd
import json
from rdflib import Graph
from utils.config import bind_graph
from utils.reDU_mapping.config_json import json_for_config
from utils.reDU_mapping.SampleExtractionMethod.mapping_redu import map_column_extraction

def mapping_create_and_run(template: str, dfs: dict[str, pd.DataFrame] | None):
    config = f"""
    [CONFIGURATION]
    # INPUT
    na_values=#N/A,N/A,#N/A N/A,n/a,NA,<NA>,#NA,NULL,null,NaN,nan,None,nul,missing value,not specified,,

    udfs=utils/udf.py
    
    [DataSource]
    mappings: {template}
    """
    
    print("Running morph-KGC...")
    kg = morph_kgc.materialize(config, dfs)
    return kg


def process(
):
    input_csv = 'matched_terms.csv'
    name = 'kg.ttl'
    kg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name)
    
    params = [
        (None, 'SampleCollectionMethod'),
        (map_column_extraction, 'SampleExtractionMethod')
    ]
    g = Graph()
    bind_graph(g)

    for map_column, path in params:
        path = f'utils/reDU_mapping/{path}/'
        if map_column:
            dfs = map_column(path + input_csv)
            with open(path + 'mapped_column.json','w') as f:
                f.write(json.dumps(dfs, indent=2))
        else:
            dfs = None

        sub_g = mapping_create_and_run(f"{path}mapping.ttl", dfs)
        json_for_config(path.rstrip('/'), sub_g)
        g += sub_g
    
    g.serialize(kg_path, format="turtle")
    print("RDF graph serialized")

if __name__ == "__main__":
    process()