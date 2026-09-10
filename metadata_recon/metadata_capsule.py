'''Create one 'capsule' per GNPS source for metadata reconciliation.
'''

import os
from re import sub
import shutil
from glob import glob
import json
import difflib
import pandas as pd
import argparse
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from collections import defaultdict

from sqlalchemy import exists


GNPS_DIR = os.path.join('mapping', 'csv_output', 'GNPS')
METADATA_FILE = os.path.join('test', 'data', 'redu_metadata.tsv')
PAPERS_DIR = os.path.join('data_retriever', 'papers_md')
OUT_DIR = os.path.join('metadata_recon', 'cap_extraction')
EVAL_CSV = os.path.join('metadata_recon', 'evaluation.csv')

EXTRACTED_COL = ['NCBITaxonomy','Country','ENVOEnvironmentBiome','ENVOEnvironmentMaterial','BiologicalSex','LifeStage','HealthStatus','AgeInYears','SampleCollectionMethod','SampleExtractionMethod']


def find_paper(pmid):
    matches = glob(os.path.join(PAPERS_DIR, f'PMID{pmid}_*.md'))
    if len(matches) < 1:
        raise ValueError(f'Warning: no papers found for PMID {pmid}')
    return matches[0]

def read_metadata():
    metadata_file = METADATA_FILE
    df_metadata = pd.read_csv(metadata_file, sep='\t', na_values='missing value')
    return df_metadata

def check_in_metadata(sp,df_metadata):
    df_source = pd.read_csv(sp, usecols=['mzml', 'collectionID'])
    df_source.drop_duplicates(subset=['mzml', 'collectionID'], inplace=True)

    
    collections = df_source['collectionID'].unique()

    if len(collections) == 0:
        print("No collectionIDs found in source file:", sp)
        return False

    df_metadata_source = df_metadata[df_metadata['ATTRIBUTE_DatasetAccession'].isin(collections)].copy()

    if len(df_metadata_source) == 0:
        print('No metadata found for collectionID: ', collections)
        return False

    df_metadata_source.drop_duplicates(inplace=True)
    return df_metadata_source

def _clean(values):
    return sorted({str(v).lower() for v in values if pd.notna(v)})

def fuzzy_distance(values_a, values_b):
    a = _clean(values_a)
    b = _clean(values_b)
    if not a or not b:
        return None

    def best_ratios(xs, ys):
        return [max(difflib.SequenceMatcher(None, x, y).ratio() for y in ys) for x in xs]

    ratios = best_ratios(a, b) + best_ratios(b, a)
    return 1 - (sum(ratios) / len(ratios))

def cosine_sim(values_a, values_b):
    a = _clean(values_a)
    b = _clean(values_b)
    if not a or not b:
        return None

    vectorizer = TfidfVectorizer(analyzer='char_wb', ngram_range=(2, 4))
    tfidf = vectorizer.fit_transform([' '.join(a), ' '.join(b)])
    return cosine_similarity(tfidf[0], tfidf[1])[0][0]

def main():
    source_paths = sorted(glob(os.path.join(GNPS_DIR, '*', 'sources.csv')))
    df_metadata = read_metadata()

    if os.path.exists(OUT_DIR):
        shutil.rmtree(OUT_DIR)
    os.makedirs(OUT_DIR)

    for sp in source_paths:
        df_metadata_source = check_in_metadata(sp, df_metadata)
        if df_metadata_source is False:
            continue

        capsule = os.path.basename(os.path.dirname(sp))
        pmid = capsule.split('_')[0]
        cap_dir = os.path.join(OUT_DIR, capsule)
        env_path = os.path.join(cap_dir, 'env.json')
        json_path = os.path.join(cap_dir, 'entities.json')

        capsule_dict = {
            'paper': find_paper(pmid),
            'json': json_path
        }

        os.makedirs(cap_dir, exist_ok=True)
        with open(env_path, 'w', encoding='utf-8') as fh:
            json.dump(capsule_dict, fh)

def evaluate():
    source_paths = sorted(glob(os.path.join(GNPS_DIR, '*', 'sources.csv')))
    df_metadata = read_metadata()

    eval_total_rows = defaultdict(lambda: {'fuzzy_distance': 0.0, 'cosine_similarity': 0.0})
    total = 0

    for sp in source_paths:
        df_metadata_source = check_in_metadata(sp, df_metadata)
        if df_metadata_source is False:
            continue

        eval_rows = []
        capsule = os.path.basename(os.path.dirname(sp))
        cap_dir = os.path.join(OUT_DIR, capsule)
        eval_path = os.path.join(cap_dir, 'evaluation.csv')
        json_path = os.path.join(cap_dir, 'entities.json')

        result = pd.read_json(json_path)
        df_metadata_to_extract = df_metadata.drop_duplicates(subset=EXTRACTED_COL)[EXTRACTED_COL]

        print(result)

        common = [c for c in result.columns if c in df_metadata_source.columns]
        for col in EXTRACTED_COL:
            for (i1, rowR), (i2, rowM) in zip(result.iterrows(), df_metadata_to_extract.iterrows()):
                print(f'{col} : {rowR[col]} - {rowM[col]}')
        return
        fuz_dist = fuzzy_distance(result[col], row[col])
        cos_sim = cosine_sim(result[col], row[col])
        eval_rows.append({
            'column': col,
            'extracted' : result[col],
            'metadata' : df_metadata_source[col],
            'fuzzy_distance': fuz_dist,
            'cosine_similarity': cos_sim,
        })
        eval_total_rows[col]['fuzzy_distance'] += fuz_dist
        eval_total_rows[col]['cosine_similarity'] += cos_sim
        total += 1
        print(result)
        return

        common = [c for c in result.columns if c in df_metadata_source.columns]
        for col in common:
            fuz_dist = fuzzy_distance(result[col], df_metadata_source[col])
            cos_sim = cosine_sim(result[col], df_metadata_source[col])
            eval_rows.append({
                'column': col,
                'extracted' : result[col],
                'metadata' : df_metadata_source[col],
                'fuzzy_distance': fuz_dist,
                'cosine_similarity': cos_sim,
            })
            eval_total_rows[col]['fuzzy_distance'] += fuz_dist
            eval_total_rows[col]['cosine_similarity'] += cos_sim
            total += 1


        eval_df = pd.DataFrame(eval_rows)
        eval_df.to_csv(eval_path, index=False)

    eval_total_rows[col]['fuzzy_distance'] /= total
    eval_total_rows[col]['cosine_similarity'] /= total
    with open(EVAL_CSV, 'w') as f:
        json.dump(eval_total_rows,f , indent=2)
    print(f'Saved evaluation to {eval_path}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(
            prog="metabokg",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            description=__doc__,
        )
    parser.add_argument('--evaluation', 
                    action='store_true',
                    help='Enable evaluation mode')

    args = parser.parse_args()
    if args.evaluation:
        evaluate()
    else:
        main()