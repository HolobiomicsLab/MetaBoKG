'''Create one 'capsule' per GNPS source for metadata reconciliation.
'''

import argparse
import os
import shutil
from glob import glob
import json
import pandas as pd

GNPS_DIR = os.path.join('mapping', 'csv_output', 'GNPS_all')
METADATA_FILE = os.path.join('test', 'data', 'redu_metadata.tsv')
PAPERS_DIR = os.path.join('data_retriever', 'papers_md')
OUT_DIR = os.path.join('metadata_recon_docker', 'capsules')
JOB_LINKS_FILE = os.path.join('data_retriever', 'job_massive_llm.csv')

def find_paper(pmid):
    matches = glob(os.path.join(PAPERS_DIR, f'PMID{pmid}_*.md'))
    if len(matches) < 1:
        raise ValueError(f'Warning: no papers found for PMID {pmid}')
    return matches[0]

def read_metadata():
    df_metadata = pd.read_csv(METADATA_FILE, sep='\t', na_values='missing value', usecols=['ATTRIBUTE_DatasetAccession', 'filename'])
    return df_metadata

def read_mapping() -> dict:
    """The MassIVE ids job_massive_llm_corrected.csv attaches to each task."""
    links = pd.read_csv(JOB_LINKS_FILE).dropna(subset=['massive_ids'])
    links['massive_ids'] = links['massive_ids'].astype(str).str.split('|')
    links = links.explode('massive_ids')
    links['massive_ids'] = links['massive_ids'].str.strip()
    links = links[links['massive_ids'] != '']
    return links.groupby('task_id', sort=False)['massive_ids'].unique().apply(list).to_dict()

def main(fresh: bool = False):
    """Build one capsule per GNPS source.

    Capsule inputs are materialised *inside* the capsule: `sources.csv` files
    are up to 1.6 GB, and pointing an agent at one makes it spend its whole run
    (and time out) reading a file it only needs two columns of.

    By default existing capsules are refreshed in place, so the `report.md`
    written by a previous agent run survives. Pass `fresh=True` to start over.
    """
    source_paths = sorted(glob(os.path.join(GNPS_DIR, '*', 'sources.csv')))
    if not source_paths:
        print('No sources found under', GNPS_DIR)
        return

    if fresh and os.path.exists(OUT_DIR):
        shutil.rmtree(OUT_DIR)

    os.makedirs(OUT_DIR, exist_ok=True)

    df_metadata = read_metadata()
    task_massive_dict = read_mapping()

    for sp in source_paths:
        folder = os.path.basename(os.path.dirname(sp))
        pmid = folder.split('_')[0]
        task = folder.split('_')[1]

        df_source = pd.read_csv(sp, usecols=['mzml'])
        df_source.drop_duplicates(inplace=True)

        

        if task not in task_massive_dict:
            continue
        massives = task_massive_dict[task]

        
        # collections = df_source['collectionID'].unique()

        if len(massives) == 0:
            print("No collectionIDs found in source file:", sp)

        df_metadata_source = df_metadata[df_metadata['ATTRIBUTE_DatasetAccession'].isin(massives)]

        if len(df_metadata_source) == 0:
            print('No metadata found for collectionID: ', massives)
            continue

        capsule = folder
        cap_dir = os.path.join(OUT_DIR, capsule)
        env_path = os.path.join(cap_dir, 'env.json')
        markdown_path = os.path.join(cap_dir, 'report.md')
        metadata_path = os.path.join(cap_dir, 'metadata.csv')
        source_path = os.path.join(cap_dir, 'source.csv')

        capsule_dict = {
            'source': source_path,
            'paper': find_paper(pmid),
            'metadata': metadata_path,
            'markdown': markdown_path
        }

        os.makedirs(cap_dir, exist_ok=True)

        df_metadata_source.to_csv(metadata_path, index=False)
        df_source.to_csv(source_path, index=False)
        with open(env_path, 'w', encoding='utf-8') as fh:
            json.dump(capsule_dict, fh)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fresh', action='store_true',
                        help='delete every existing capsule (and its report.md) first')
    main(**vars(parser.parse_args()))
