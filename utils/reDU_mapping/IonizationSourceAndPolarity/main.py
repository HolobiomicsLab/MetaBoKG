import os

import pandas as pd

def read_metadata(file: str,path:str):
    df = pd.read_csv(file, sep='\t', na_values='missing value')

    df = df[['IonizationSourceAndPolarity']]

    df.dropna(how='all',inplace=True)

    df['Polarity'] = df['IonizationSourceAndPolarity'].str.extract(r'\((.*?)\)')

    df['IonizationSource'] = df['IonizationSourceAndPolarity'].str.replace(r'\s*\(.*?\)', '', regex=True)

    df.drop_duplicates(inplace=True)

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


def process():
    input_csv = 'test/data/redu_metadata.tsv'
    path = os.path.dirname(__file__)

    read_metadata(input_csv,path)

if __name__ == "__main__":
    process()