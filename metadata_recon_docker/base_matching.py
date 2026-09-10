import json
import os
import re
import sys
from glob import glob

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GNPS_DIR = os.path.join(ROOT, 'mapping', 'csv_output', 'GNPS_all')
REDU_FILE = os.path.join(ROOT, 'test', 'data', 'redu_metadata.tsv')
JOB_LINKS_FILE = os.path.join(ROOT, 'data_retriever', 'job_massive_llm.csv')
OUT_DIR = os.path.join(ROOT, 'metadata_recon', 'matching')

def read_metadata() -> pd.DataFrame:
    df_metadata = pd.read_csv(
        REDU_FILE,
        sep=',',
        na_values='missing value',
        usecols=['ATTRIBUTE_DatasetAccession', 'filename'],
    )
    df_metadata.rename(columns={'ATTRIBUTE_DatasetAccession': 'collectionID'}, inplace=True)
    return df_metadata


def read_source(source_file) -> pd.DataFrame:
    df_source = pd.read_csv(source_file, usecols=['mzml'])
    df_source.drop_duplicates(inplace=True)
    return df_source

def read_mapping() -> dict:
    """The MassIVE ids job_massive_llm_corrected.csv attaches to each task."""
    links = pd.read_csv(JOB_LINKS_FILE).dropna(subset=['massive_ids'])
    links['massive_ids'] = links['massive_ids'].astype(str).str.split('|')
    links = links.explode('massive_ids')
    links['massive_ids'] = links['massive_ids'].str.strip()
    links = links[links['massive_ids'] != '']
    return links.groupby('task_id', sort=False)['massive_ids'].unique().apply(list).to_dict()

def reconciliate(metadata, source) -> pd.DataFrame:
    pass

def main():
    source_paths = sorted(glob(os.path.join(GNPS_DIR, '*', 'sources.csv')))
    if not source_paths:
        print('No sources found under', GNPS_DIR)
        return

    df_metadata = read_metadata()
    task_massive_dict = read_mapping()

    for sp in source_paths:
        folder = os.path.basename(os.path.dirname(sp))
        pmid = folder.split('_')[0]
        task = folder.split('_')[1]

        df_source = pd.read_csv(sp, usecols=['mzml'])
        df_source.drop_duplicates(subset=['mzml'], inplace=True)

        if task not in task_massive_dict:
            continue
        
        massives = task_massive_dict[task]

        df_metadata_source = df_metadata[df_metadata['ATTRIBUTE_DatasetAccession'].isin(massives)]

        if len(df_metadata_source) == 0:
            print('No metadata found for collectionID: ', massives)
            continue

        merged = reconciliate(df_metadata_source, df_source)

        if merged['filename'].notna().any():
            merged.to_csv(os.path.join(OUT_DIR, f'{folder}.csv'), index=False)


if __name__ == '__main__':
    main()

