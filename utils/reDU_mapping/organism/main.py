import os

import morph_kgc
import pandas as pd
from rdflib import Graph
from utils.config import bind_graph,namespaces
from utils.reDU_mapping.config_json import json_for_config

def read_metadata(file: str,path:str):

    columns = ['NCBITaxonomy','Country','ENVOEnvironmentBiomeIndex','ENVOEnvironmentMaterialIndex','BiologicalSex','LifeStage','HealthStatus','AgeInYears']

    df = pd.read_csv(file, sep='\t', na_values='missing value', usecols=columns)

    #columns = ['NCBITaxonomy','Country','ENVOEnvironmentBiomeIndex','ENVOEnvironmentMaterialIndex','BiologicalSex','LifeStage','HealthStatus','AgeInYears']
    df = df[columns]

    df.dropna(how='all',inplace=True)

    df.loc[:,'iri'] = df.apply(
    lambda x: '_'.join(x.dropna().astype(str)), axis=1)


    df['NCBITaxonomy'] = df['NCBITaxonomy'].fillna('131567')
    df['NCBITaxonomy'] = namespaces['NCBITaxon']  + df['NCBITaxonomy'].str.split('|').str[0]
    

    df.to_csv(f'{path}/sub_metadata.csv',index=False)

    return {'sample' : df}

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
    input_csv = 'test/data/redu_metadata.tsv'
    name = 'kg.ttl'
    path = os.path.dirname(__file__)
    base = "https://ns.inria.fr/metaboKG/data/class/"
    
    print(path)
    g = Graph()
    bind_graph(g)

    dfs = read_metadata(input_csv,path)
    df = dfs['sample']
    sub_metadata_row = len(df)
    print(f"len(df) = {sub_metadata_row}")

    g += mapping_yml(path)

    sparql_query = """
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    SELECT (COUNT(?s) AS ?count) WHERE {
        ?s a owl:NamedIndividual.
    }
    """
    for row in g.query(sparql_query):
        individual = int(row[0])
        print(f"owl:NamedIndividual count = {individual}")
    g.serialize(f'{path}/{name}', format="turtle", base=base)
    print("RDF graph serialized")

    saved = (sub_metadata_row - individual)/sub_metadata_row * 100 # 98.4%

    print(f'Saved {saved:.1f}% of original dataset')

    json_for_config(path)

if __name__ == "__main__":
    process()