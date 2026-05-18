import re

import pandas as pd

def map_column_extraction(input_csv: str):# -> tuple[list[Any], LiteralString]:
    df = pd.read_csv(input_csv)

    records = []
    for _, row in df.iterrows():
        term = str(row["term"]).strip()
        raw_uri = str(row["uri"]).strip()

        record = {"term": term, "component":[]}

        if term == 'water (100%) (deg_C_NOS)':
            record["component"].append({'class': raw_uri, 'volume':'100%'})
        elif term == 'water (94_deg_C)':
            record["component"].append({'class': raw_uri, 'volume':'100%'})
            record['temperature'] = '94'
        elif term == 'water (95_deg_C)':
            record["component"].append({'class': raw_uri, 'volume':'100%'})
            record['temperature'] = '95'
        else:

            if '+ 0.1% formic acid' in term:
                term = term.replace('+ 0.1% formic acid','').strip()
                record["component"].append({'class': 'CHEBI:30751', 'volume':'0.1%'})

            if term == 'ethanol-water (4:1),boiling':
                record['temperature'] = '100'
                term = term.replace(',boiling','')

            m = re.search(r'\(([^)]+)\)', term)
            if m:
                term = term.replace(str(m), '').strip()
            numbers = re.findall(r'\d+\.?\d*%?', term)

            uris = raw_uri.split(";")
            for el,num in zip(uris,numbers):
                record["component"].append({'class': el, 'volume':num})

        records.append(record)

    return records