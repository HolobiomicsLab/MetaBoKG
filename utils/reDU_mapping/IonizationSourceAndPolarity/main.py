import os

import morph_kgc
import pandas as pd
from rdflib import Graph
from utils.config import bind_graph,namespaces

def read_metadata(file: str,path:str):
    df = pd.read_csv(file, sep='\t', na_values='missing value')

    df = df[['IonizationSourceAndPolarity']]

    df.dropna(how='all',inplace=True)

    df['Polarity'] = df['IonizationSourceAndPolarity'].str.extract(r'\((.*?)\)')

    df['IonizationSource'] = df['IonizationSourceAndPolarity'].str.replace(r'\s*\(.*?\)', '', regex=True)

    ionization_map= {
    'atmospheric pressure chemical ionization': 'MS:1000070',
    'atmospheric pressure photoionization': 'MS:1000382',
    'electron ionization': 'MS:1000389',
    'electrospray ionization': 'MS:1000073'
    }
    df['IonizationSource'] = df['IonizationSource'].map(ionization_map)
    
    polarity_map = {'negative':'MS:1000076',
    'positive':'MS:1000077',
    'alternating':'MS:1002833'}
    df['Polarity'] = df['Polarity'].map(polarity_map)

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
    base = "http://metaboKG.com/data/class/"
    
    print(path)
    g = Graph()
    bind_graph(g)

    dfs = read_metadata(input_csv,path)
    #df = dfs['sample']
    #sub_metadata_row = len(df)
    #print(f"len(df) = {sub_metadata_row}")

    #g += mapping_yml(path)
    g.serialize(f'{path}/{name}', format="turtle", base=base)
    print("RDF graph serialized")

if __name__ == "__main__":
    process()