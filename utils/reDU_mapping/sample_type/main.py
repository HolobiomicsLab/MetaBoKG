import os

import morph_kgc
import pandas as pd
from rdflib import Graph
from utils.config import bind_graph

def read_metadata(file: str, path: str):
    df = pd.read_csv(file, sep='\t', na_values='missing value')

    sub_df = df[['SampleType','SampleTypeSub1']].copy()

    """sub_df.loc[:,'iri'] = sub_df.apply(
    lambda x: '_'.join(x.dropna().astype(str)), axis=1
    )"""


    sub_df.to_csv(f'{path}/sub_metadata.csv',index=False)

    return {'sample' : sub_df}

def mapping_create_and_run(path: str, dfs: dict[str, pd.DataFrame]):
    config = f"""
    [CONFIGURATION]
    # INPUT
    na_values=#N/A,N/A,#N/A N/A,n/a,NA,<NA>,#NA,NULL,null,NaN,nan,None,nul,not specified,missing value,,

    udfs=utils/udf.py
    
    [DataSource]
    mappings: {path}mapping.ttl
    file_path: {path}sub_metadata.csv
    """
    
    print("Running morph-KGC...")
    kg = morph_kgc.materialize(config, dfs)
    return kg

def mapping_yml(path:str):
    config = f"""
    [CONFIGURATION]
    na_values=#N/A,N/A,#N/A N/A,n/a,NA,<NA>,#NA,NULL,null,NaN,nan,None,nul,not specified,missing value,pd.Na

    udfs=utils/udf.py
    
    [DataSource]
    mappings: {path}/mapping.yml
    file_path: {path}/sub_metadata.csv
    """

    kg = morph_kgc.materialize(config)
    return kg


def process(
):
    input_csv = 'test/data/redu_metadata.tsv'
    name = 'kg.ttl'
    path = os.path.dirname(__file__)
    base = "https://ns.inria.fr/metaboKG/data/annotation/"
    
    g = Graph()
    bind_graph(g)

    dfs = read_metadata(input_csv,path)
           
    g += mapping_yml(path)
    #g += mapping_create_and_run(path,dfs)
    
    g.serialize(f'{path}/{name}', format="turtle", base=base)
    print("RDF graph serialized")

if __name__ == "__main__":
    process()