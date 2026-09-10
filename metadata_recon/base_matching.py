"""Match the mzML files of every GNPS job against the Pan-ReDU metadata.

Each job (a ``sources.csv`` under ``mapping/csv_output/GNPS_all``) is handled by
one of two strategies:

* the job's MassIVE ids are known from ``job_massive_llm_corrected.csv``: the
  Pan-ReDU metadata is restricted to the collections that intersection yields
  and every match method is applied to the file names of that subset;
* the job has no known collection: its file names are matched *exactly* against
  the Pan-ReDU file names that belong to a single collection, which recovers the
  collectionID the job was run on.

One CSV per task is written to ``metadata_recon/matching`` -- only for tasks
with at least one match.

``match_method`` says how much work a match took: ``exact`` when the two file
names are written identically, ``normalized`` when they only meet once
extension, case and separators are levelled, ``trailing_token`` when a trailing
token had to be dropped as well, ``dropped_index`` when a numeric replicate
index inserted before the polarity suffix had to be dropped.
"""

import os
import re
from glob import glob

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GNPS_DIR = os.path.join(ROOT, 'mapping', 'csv_output', 'GNPS_all')
REDU_FILE = os.path.join(ROOT, 'test', 'data', 'redu_metadata.tsv')
JOB_LINKS_FILE = os.path.join(ROOT, 'metadata_recon', 'job_massive_llm_corrected.csv')
OUT_DIR = os.path.join(ROOT, 'metadata_recon', 'matching')

EXT_RE = re.compile(
    r'\.(?:mzml|mzxml|raw|d|mgf|mzdata|cdf|wiff|scan|txt|tsv|csv)$',
    re.IGNORECASE,
)

COLUMNS = ['mzml', 'base', 'filename', 'collectionID', 'match_method']


# --------------------------------------------------------------------------- #
# inputs
# --------------------------------------------------------------------------- #

def read_metadata(metadata_file, sep='\t') -> pd.DataFrame:
    df = pd.read_csv(
        metadata_file,
        sep=sep,
        na_values='missing value',
        usecols=['ATTRIBUTE_DatasetAccession', 'filename'],
    )
    return df.rename(columns={'ATTRIBUTE_DatasetAccession': 'collectionID'})


def read_source(source_file) -> pd.DataFrame:
    """The files a GNPS job ran on. The source's own collectionID is ignored."""
    df = pd.read_csv(source_file, usecols=['mzml'])
    return df.drop_duplicates(subset=['mzml'])


def read_links() -> dict:
    """The MassIVE ids job_massive_llm_corrected.csv attaches to each task."""
    links = pd.read_csv(JOB_LINKS_FILE)
    links = links[links['massive_ids'].notna()]

    collections = {}
    for task_id, ids in zip(links['task_id'], links['massive_ids'].astype(str)):
        for collection in (part.strip() for part in ids.split('|')):
            if collection:
                collections.setdefault(task_id, []).append(collection)
    return {task: list(dict.fromkeys(ids)) for task, ids in collections.items()}


# --------------------------------------------------------------------------- #
# file names
# --------------------------------------------------------------------------- #

def basename(s: pd.Series) -> pd.Series:
    """The file name as written, path stripped -- no normalization."""
    return s.fillna('').astype(str).str.split(r'[/\\]').str[-1]


def normalize(s: pd.Series) -> pd.Series:
    """The file name without extension, case or separator differences."""
    return (
        basename(s)
        .str.replace(EXT_RE, '', regex=True)
        .str.replace(r'[.\-]', '_', regex=True)
        .str.lower()
    )


def _keyed(df, column, key) -> pd.DataFrame:
    out = df.copy()
    out['base'] = key(out[column])
    return out[out['base'] != '']


def _dropped_index_base(base: str, candidates):
    """The candidate matching ``base`` once a numeric replicate index is dropped.

    Some MassIVE uploads carry a replicate index (``_01``, ``_02``...) inserted
    before the polarity suffix (e.g. ``foo_01_neg``) while the source file the
    GNPS job was run on has none (``foo_neg``). The dropped token isn't
    necessarily the last one, so every position is tried. Several replicates of
    the same sample often collapse onto the same ``base``; since the source
    carries no way to tell them apart, the lowest-numbered one is returned.
    """
    tokens = base.split('_')
    hits = {}
    for candidate in candidates:
        cand = candidate.split('_')
        if len(cand) != len(tokens) + 1:
            continue
        i = 0
        while i < len(tokens) and cand[i] == tokens[i]:
            i += 1
        if cand[i].isdigit() and cand[i + 1:] == tokens[i:]:
            hits[candidate] = int(cand[i])
    return min(hits, key=hits.get) if hits else None


def _alias(base, candidates):
    """The single candidate ``base`` reduces to, with the rule that found it."""
    trailing = {base.rsplit('_', 1)[0]} if '_' in base else set()
    hits = {m for m in trailing if m in candidates}
    hits |= {m for m in candidates if '_' in m and m.rsplit('_', 1)[0] == base}
    if len(hits) == 1:
        return next(iter(hits)), 'trailing_token'

    dropped = _dropped_index_base(base, candidates)
    if dropped is not None:
        return dropped, 'dropped_index'
    return None


# --------------------------------------------------------------------------- #
# matching
# --------------------------------------------------------------------------- #

def match_exact(metadata, source) -> pd.DataFrame:
    """Match source files to metadata files on their name as written."""
    src = _keyed(source, 'mzml', basename).drop_duplicates(subset=['base'])
    md = _keyed(metadata, 'filename', basename).drop_duplicates(
        subset=['base', 'collectionID']
    )

    merged = src.merge(md, on='base', how='left')
    merged['match_method'] = None
    merged.loc[merged['filename'].notna(), 'match_method'] = 'exact'
    return merged[COLUMNS]


def match_all(metadata, source) -> pd.DataFrame:
    """Match source files to metadata files with every method.

    ``metadata`` carries the collections the job is linked to, so the file name
    alone decides the match; the collectionID of the matched row is reported
    back. A source file whose name occurs in several of those collections
    yields one row per collection, so the ambiguity stays visible.
    """
    src = _keyed(source, 'mzml', normalize).drop_duplicates(subset=['base'])
    md = _keyed(metadata, 'filename', normalize).drop_duplicates(
        subset=['base', 'collectionID']
    )

    merged = src.merge(md, on='base', how='left')
    same_name = basename(merged['mzml']).eq(basename(merged['filename']))
    merged['match_method'] = None
    merged.loc[merged['filename'].notna(), 'match_method'] = 'normalized'
    merged.loc[merged['filename'].notna() & same_name, 'match_method'] = 'exact'

    unmatched = merged[merged['filename'].isna()]
    candidates = set(md['base'])
    aliases = {}
    for base in unmatched['base'].unique():
        found = _alias(base, candidates)
        if found is not None:
            aliases[base] = found
    if not aliases:
        return merged[COLUMNS]

    recovered = unmatched.loc[unmatched['base'].isin(aliases), ['mzml', 'base']].copy()
    recovered['match_method'] = recovered['base'].map(lambda b: aliases[b][1])
    recovered['alias'] = recovered['base'].map(lambda b: aliases[b][0])
    recovered = recovered.merge(
        md.rename(columns={'base': 'alias'}), on='alias', how='left'
    ).drop(columns=['alias'])

    kept = merged[merged['filename'].notna() | ~merged['base'].isin(aliases)]
    return pd.concat([kept, recovered], ignore_index=True)[COLUMNS]


def unique_names(metadata) -> pd.DataFrame:
    """Metadata rows whose file name belongs to a single collection."""
    md = _keyed(metadata, 'filename', basename).drop_duplicates(
        subset=['base', 'collectionID']
    )
    md = md[md.groupby('base')['collectionID'].transform('size') == 1]
    return md.drop(columns=['base'])


# --------------------------------------------------------------------------- #
# reporting
# --------------------------------------------------------------------------- #

def report(label, merged):
    """How many of the job's files Pan-ReDU describes, and under which id."""
    hits = merged[merged['filename'].notna()]
    print(f'{label}: {hits["base"].nunique()} of {merged["base"].nunique()} files matched')
    for acc, g in hits.groupby('collectionID'):
        print(f'    {acc}: {g["base"].nunique()} files')


def matched_collections(merged, min_ratio=0.5) -> pd.DataFrame:
    """The MassIVE dataset most of the files were matched to, if any.

    Pan-ReDU also covers MetaboLights and Workbench, but a GNPS job runs on a
    MassIVE dataset, so only MSV accessions are kept; when several of them are
    hit, the one carrying the most files wins. A dataset accounting for less
    than ``min_ratio`` of the files is too thin to name the job's source.
    """
    total = merged['base'].nunique()
    hits = merged[merged['filename'].notna()]
    hits = hits[hits['collectionID'].astype(str).str.startswith('MSV')]
    counts = (
        hits.groupby('collectionID')['base']
        .nunique()
        .sort_values(ascending=False)
        .reset_index(name='matched')
        .head(1)
    )
    return counts[counts['matched'] >= min_ratio * total]


# --------------------------------------------------------------------------- #
# driver
# --------------------------------------------------------------------------- #

def main():
    source_paths = sorted(glob(os.path.join(GNPS_DIR, '*', 'sources.csv')))
    if not source_paths:
        print('No sources found under', GNPS_DIR)
        return

    os.makedirs(OUT_DIR, exist_ok=True)

    links = read_links()
    redu = read_metadata(REDU_FILE)
    redu_unique = unique_names(redu)
    print(f'{len(redu_unique)} file names are unique in Pan-ReDU')

    recovered = []
    written = 0
    for source_path in source_paths:
        folder = os.path.basename(os.path.dirname(source_path))
        task_id = folder.split('_', 1)[-1]
        source = read_source(source_path)

        # the collections the job csv records, kept to those Pan-ReDU knows
        metadata = redu[redu['collectionID'].isin(links.get(task_id, []))]

        if not metadata.empty:
            merged = match_all(metadata, source)
            report(folder, merged)
        else:
            # no known collection: recover it from file names unique in Pan-ReDU
            merged = match_exact(redu_unique, source)
            counts = matched_collections(merged)
            if counts.empty:
                print(f'{folder}: no unique Pan-ReDU file name matched exactly')
            else:
                print(f'{folder}: recovered ' + ', '.join(
                    f'{row.collectionID} ({row.matched} files)'
                    for row in counts.itertuples(index=False)
                ))
                counts = counts.assign(
                    task_id=task_id,
                    folder=folder,
                    source_files=merged['base'].nunique(),
                )
                recovered.append(counts)

        if merged['filename'].notna().any():
            merged.to_csv(os.path.join(OUT_DIR, f'{folder}.csv'), index=False)
            written += 1

    columns = ['task_id', 'folder', 'collectionID', 'matched', 'source_files']
    recovered_df = (
        pd.concat(recovered)[columns] if recovered else pd.DataFrame(columns=columns)
    )
    out_path = os.path.join(OUT_DIR, 'recovered_massive_ids.csv')
    recovered_df.to_csv(out_path, index=False)

    print(f'\n{written} of {len(source_paths)} tasks have at least one match')
    print('\n=== MassIVE ids recovered from unique Pan-ReDU file names ===')
    for row in recovered_df.itertuples(index=False):
        print(f'{row.task_id}\t{row.collectionID}\t{row.matched}/{row.source_files} files')
    print('written to', out_path)


if __name__ == '__main__':
    main()
