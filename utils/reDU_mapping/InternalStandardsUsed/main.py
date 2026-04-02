from pathlib import Path

import pandas as pd
import json

folder = Path('utils/reDU_mapping/IonizationSourceAndPolarity/')
input_file = folder / 'matched_terms.csv'
output_file = folder / 'mapped.json'

df = pd.read_csv(input_file)

df_dict = dict()
for terms , uris in zip(df['term'], df['uri']):
    if pd.notna(terms) and pd.notna(uris):
        for t, u in zip(terms.split(';'), uris.split(';')):
            df_dict[t] = u


with open(output_file, 'w') as f:
    json.dump(df_dict, f, indent=2)