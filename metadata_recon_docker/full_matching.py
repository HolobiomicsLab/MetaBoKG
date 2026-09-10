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
        sep='\t',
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

def _basename(path) -> str:
    return str(path).replace('\\', '/').rstrip('/').split('/')[-1]


_EXTENSION_RE = re.compile(r'\.[A-Za-z0-9]+$')


def _strip_extension(name: str) -> str:
    return _EXTENSION_RE.sub('', name)


def _normalise_separators(name: str) -> str:
    return re.sub(r'[.\-]+', '_', name.lower())


def _exact_key(name: str) -> str:
    return name


def _separator_key(name: str) -> str:
    return _normalise_separators(_strip_extension(_basename(name)))


def _replicate_key(name: str) -> str:
    parts = _strip_extension(_basename(name)).split('_')
    if (len(parts) >= 3 and parts[-1] and not parts[-1].isdigit()
            and parts[-2].isdigit() and len(parts[-2]) <= 3):
        del parts[-2]
    return _normalise_separators('_'.join(parts))


_STRATEGIES = (
    (_exact_key, 'exact'),
    (_separator_key, 'other match'),
    (_replicate_key, 'other match'),
)


def reconciliate(metadata, source) -> pd.DataFrame:
    columns = ['mzml', 'base', 'filename', 'collectionID', 'match_method']
    if metadata is None or source is None or len(source) == 0:
        return pd.DataFrame(columns=columns)

    meta = metadata.copy()
    if 'collectionID' not in meta.columns and 'ATTRIBUTE_DatasetAccession' in meta.columns:
        meta = meta.rename(columns={'ATTRIBUTE_DatasetAccession': 'collectionID'})
    meta = meta[['collectionID', 'filename']].dropna(subset=['filename'])
    meta['base'] = meta['filename'].map(_basename)

    lookup = {}
    for base, filename, collection_id in zip(meta['base'], meta['filename'], meta['collectionID']):
        for key_fn, _ in _STRATEGIES:
            lookup.setdefault((key_fn.__name__, key_fn(base)), []).append((filename, collection_id))

    rows = []
    for mzml in source['mzml'].dropna().drop_duplicates():
        base = _basename(mzml)
        hits = None
        match_method = None
        for key_fn, method in _STRATEGIES:
            hits = lookup.get((key_fn.__name__, key_fn(base)))
            if hits:
                match_method = method
                break
        if not hits:
            rows.append((mzml, base, None, None, None))
            continue
        seen_collections = set()
        for filename, collection_id in hits:
            if collection_id in seen_collections:
                continue
            seen_collections.add(collection_id)
            rows.append((mzml, base, filename, collection_id, match_method))

    return pd.DataFrame(rows, columns=columns)

def main():
    source_paths = sorted(glob(os.path.join(GNPS_DIR, '*', 'sources.csv')))
    if not source_paths:
        print('No sources found under', GNPS_DIR)
        return

    df_metadata = read_metadata()
    task_massive_dict = read_mapping()
    os.makedirs(OUT_DIR, exist_ok=True)

    for sp in source_paths:
        folder = os.path.basename(os.path.dirname(sp))
        pmid = folder.split('_')[0]
        task = folder.split('_')[1]

        df_source = pd.read_csv(sp, usecols=['mzml'])
        df_source.drop_duplicates(subset=['mzml'], inplace=True)

        if task not in task_massive_dict:
            continue
        
        massives = task_massive_dict[task]

        df_metadata_source = df_metadata[df_metadata['collectionID'].isin(massives)]

        if len(df_metadata_source) == 0:
            print('No metadata found for collectionID: ', massives)
            continue

        merged = reconciliate(df_metadata_source, df_source)

        if merged['filename'].notna().any():
            merged.to_csv(os.path.join(OUT_DIR, f'{folder}.csv'), index=False)


if __name__ == '__main__':
    main()

