'''Create one 'capsule' per GNPS source for metadata reconciliation.

The collections a job was run on come from the human-curated
job_massive_llm_corrected.csv, not from the collectionID column of the job's own
sources.csv. A job the csv links to no MassIVE id, or whose ids Pan-ReDU does
not describe, gets no capsule: there is nothing to reconcile it against.
'''

import os
import shutil
from glob import glob
import json
import pandas as pd

GNPS_DIR = os.path.join('mapping', 'csv_output', 'GNPS')
METADATA_FILE = os.path.join('test', 'data', 'redu_metadata.tsv')
PAPERS_DIR = os.path.join('data_retriever', 'papers_md')
JOB_LINKS_FILE = os.path.join('metadata_recon', 'job_massive_llm_corrected.csv')
OUT_DIR = os.path.join('metadata_recon', 'capsules')


def find_paper(pmid):
    matches = glob(os.path.join(PAPERS_DIR, f'PMID{pmid}_*.md'))
    if len(matches) < 1:
        raise ValueError(f'Warning: no papers found for PMID {pmid}')
    return matches[0]

def read_metadata():
    df_metadata = pd.read_csv(METADATA_FILE, sep='\t', na_values='missing value', usecols=['ATTRIBUTE_DatasetAccession', 'filename'])
    return df_metadata

def read_links():
    """The MassIVE ids job_massive_llm_corrected.csv attaches to each task."""
    links = pd.read_csv(JOB_LINKS_FILE)
    links = links[links['massive_ids'].notna()]
    links = links[links['massive_ids'].astype(str).str.strip().ne('')]

    collections = {}
    for task_id, ids in zip(links['task_id'], links['massive_ids'].astype(str)):
        for collection in (part.strip() for part in ids.split('|')):
            if collection:
                collections.setdefault(task_id, []).append(collection)
    return {task: list(dict.fromkeys(ids)) for task, ids in collections.items()}

def main():
    source_paths = sorted(glob(os.path.join(GNPS_DIR, '*', 'sources.csv')))
    if not source_paths:
        print('No sources found under', GNPS_DIR)
        return

    shutil.rmtree(OUT_DIR)
    os.makedirs(OUT_DIR)

    df_metadata = read_metadata()
    links = read_links()

    for sp in source_paths:
        folder = os.path.basename(os.path.dirname(sp))
        pmid = folder.split('_')[0]
        task_id = folder.split('_', 1)[-1]

        collections = links.get(task_id)

        if not collections:
            print('No curated MassIVE id for job:', folder)
            continue

        df_metadata_source = df_metadata[df_metadata['ATTRIBUTE_DatasetAccession'].isin(collections)]

        if len(df_metadata_source) == 0:
            print('No metadata found for collectionID: ', collections)
            continue

        capsule = folder
        cap_dir = os.path.join(OUT_DIR, capsule)
        env_path = os.path.join(cap_dir, 'env.json')
        markdown_path = os.path.join(cap_dir, 'report.md')
        metadata_path = os.path.join(cap_dir, 'metadata.csv')

        capsule_dict = {
            'source': sp,
            'paper': find_paper(pmid),
            'metadata': metadata_path,
            'markdown': markdown_path
        }

        os.makedirs(cap_dir, exist_ok=True)

        df_metadata_source.to_csv(metadata_path, index=False)
        with open(env_path, 'w', encoding='utf-8') as fh:
            json.dump(capsule_dict, fh)


if __name__ == '__main__':
    main()
