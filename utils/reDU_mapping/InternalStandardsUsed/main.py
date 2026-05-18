import os
from pathlib import Path

import morph_kgc
import pandas as pd

from rdflib import Graph

from utils.config import bind_graph
from utils.reDU_mapping.config_json import json_for_config


"""df = pd.read_csv(input_file)

df_dict = dict()
for terms , uris in zip(df['term'], df['uri']):
    if pd.notna(terms) and pd.notna(uris):
        for t, u in zip(terms.split(';'), uris.split(';')):
            df_dict[t] = u


with open(output_file, 'w') as f:
    json.dump(df_dict, f, indent=2)"""


def read_metadata(file: str,path:str):
    df = pd.read_csv(file)

    df['term'] = df['term'].str.split(';')
    df['uri'] = df['uri'].str.split(';')
    df = df.explode(['term', 'uri']).drop_duplicates(subset=['term', 'uri'])

    df.to_csv(path, index=False)

def mapping_yml(path:str):
    config = f"""
    [CONFIGURATION]
    na_values=#N/A,N/A,#N/A N/A,n/a,NA,<NA>,#NA,NULL,null,NaN,nan,None,nul,not specified,missing value,,

    udfs=utils/udf.py
    
    [DataSource]
    mappings: {path}/mapping.yml
    file_path: {path}/sub_metadata.csv
    """

    kg = morph_kgc.materialize(config)
    return kg


def process():
    #input_csv = 'test/data/redu_metadata.tsv'
    name = 'kg.ttl'
    path = os.path.dirname(__file__)
    base = "https://ns.inria.fr/metaboKG/data/class/"

    folder = Path('utils/reDU_mapping/InternalStandardsUsed/')
    input_file = folder / 'matched_terms.csv'
    output_file = folder / 'sub_metadata.csv'
    
    print(path)
    g = Graph()
    bind_graph(g)

    read_metadata(str(input_file),str(output_file))

    g += mapping_yml(path)

    g.serialize(f'{path}/{name}', format="turtle", base=base)
    print("RDF graph serialized")

    json_for_config(path)

if __name__ == "__main__":
    process()