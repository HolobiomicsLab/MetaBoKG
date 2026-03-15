from pathlib import Path

import pandas as pd
import json

folder = Path('utils/reDU_mapping/classic/')
input_file = folder / 'matched_terms.csv'
output_file = folder / 'mapped.json'

df = pd.read_csv(input_file)

df_dict = dict(zip(df['term'], df['uri_1']))

with open(output_file, 'w') as f:
    json.dump(df_dict, f, indent=2)