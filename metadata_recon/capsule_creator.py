'''Create one 'capsule' per GNPS source for metadata reconciliation.
'''

import os
import shutil
from glob import glob
import json
import pandas as pd

GNPS_DIR = os.path.join('mapping', 'csv_output', 'GNPS')
METADATA_FILE = os.path.join('test', 'data', 'redu_metadata.tsv')
LINK_SCRIPT = 'metadata_recon/base_matching.py'
PAPERS_DIR = os.path.join('data_retriever', 'papers_md')
OUT_DIR = os.path.join('metadata_recon', 'capsules')


def find_paper(pmid):
    matches = glob(os.path.join(PAPERS_DIR, f'PMID{pmid}_*.md'))
    if len(matches) < 1:
        raise ValueError(f'Warning: no papers found for PMID {pmid}')
    return matches[0]

def read_metadata():
    metadata_file = METADATA_FILE
    df_metadata = pd.read_csv(metadata_file, sep='\t', na_values='missing value', usecols=['ATTRIBUTE_DatasetAccession', 'filename'])
    return df_metadata

def main():
    source_paths = sorted(glob(os.path.join(GNPS_DIR, '*', 'sources.csv')))
    if not source_paths:
        print('No sources found under', GNPS_DIR)
        return

    shutil.rmtree(OUT_DIR)
    os.makedirs(OUT_DIR)

    df_metadata = read_metadata()

    for sp in source_paths:
        folder = os.path.basename(os.path.dirname(sp))
        pmid = folder.split('_')[0]

        df_source = pd.read_csv(sp, usecols=['mzml', 'collectionID'])
        df_source.drop_duplicates(subset=['mzml', 'collectionID'], inplace=True)

        
        collections = df_source['collectionID'].unique()

        if len(collections) == 0:
            print("No collectionIDs found in source file:", sp)

        df_metadata_source = df_metadata[df_metadata['ATTRIBUTE_DatasetAccession'].isin(collections)]





        # if len(collections - metadata_collections) > 0:
        #     print('Warning: some collectionIDs in', sp, 'are not in the metadata file')

        

        # if not set(collections).issubset(set(metadata_collections)):
        #     print(f'Warning: some collectionIDs in {sp} are not in the metadata file')
        #     print('  source collections:', collections)
        #     print('  metadata collections:', metadata_collections)
        #     continue
        # mzml_metadata = df_metadata_gr.get_group(collections)['filename']
        if len(df_metadata_source) == 0:
            print('No metadata found for collectionID: ', collections)
            continue

        # print(mzml_metadata['A'])

        
        # break

        # df_source_gr = df_source.groupby(by=['collectionID'], group_keys=True)
        # for collectionID, group in df_source_gr:
        #     collectionID = collectionID[0]
        #     if collectionID not in df_metadata_gr.groups:
        #         print('No metadata found for collectionID: ', collectionID)
        #         continue
        #     mzml_metadata = df_metadata_gr.get_group((collectionID,))['filename']
        #     if mzml_metadata.empty:
        #         print('No metadata found for collectionID: ', collectionID)
        #         continue

        #     capsule = folder + f'_{collectionID}'
        capsule = folder
        cap_dir = os.path.join(OUT_DIR, capsule)
        env_path = os.path.join(cap_dir, 'env.json')
        script_path = os.path.join(cap_dir, 'script.py')
        markdown_path = os.path.join(cap_dir, 'report.md')
        output_path = os.path.join(cap_dir, 'output.csv')
        metadata_path = os.path.join(cap_dir, 'metadata.csv')

        capsule_dict = {
            'source': sp,
            'paper': find_paper(pmid),
            'metadata': metadata_path,
            'output': output_path,
            'script': script_path,
            'markdown': markdown_path
        }

        os.makedirs(cap_dir, exist_ok=True)

        shutil.copyfile(LINK_SCRIPT, script_path)
        with open(script_path, 'r', encoding='utf-8') as fh:
            script_content = fh.read()
            script_content = script_content.replace("env.json", env_path)
        with open(script_path, 'w', encoding='utf-8') as fh:
            fh.write(script_content)

        df_metadata_source.to_csv(metadata_path, index=False)
        with open(env_path, 'w', encoding='utf-8') as fh:
            json.dump(capsule_dict, fh)


if __name__ == '__main__':
    main()
