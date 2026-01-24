import sys
import morph_kgc
#import requests
from pyteomics import mztab
import pandas as pd
import os

MS = "http://purl.obolibrary.org/obo/MS_"
PROP = "http://metaboKG.com/schema/property/"

LOGS_LEVEL = "WARNING"

def mzTab_to_csv(mztab_file):
# Parse the mzTab file

    print(f"Parsing mzTab file: {mztab_file}")
    mztab_df = mztab.MzTab(mztab_file)

    # Extract tables
    small_molecule_table: pd.DataFrame = mztab_df.small_molecule_table # type: ignore
    small_molecule_feature_table: pd.DataFrame = mztab_df.small_molecule_feature_table # type: ignore
    small_molecule_evidence_table: pd.DataFrame = mztab_df.small_molecule_evidence_table # type: ignore

    data_dict = {
        "small_molecule_table": small_molecule_table,
        "small_molecule_feature_table": small_molecule_feature_table,
        "small_molecule_evidence_table": small_molecule_evidence_table
    }


    return data_dict

    print("Small molecule table shape:", small_molecule_table.shape)
    print("Small molecule feature table shape:", small_molecule_feature_table.shape)
    print("Small molecule evidence table shape:", small_molecule_evidence_table.shape)

    # Save as CSV files
    output_dir = 'mapping/csv_output'
    os.makedirs(output_dir, exist_ok=True)

    small_molecule_csv = os.path.join(output_dir, 'small_molecule.csv')
    small_molecule_feature_csv = os.path.join(output_dir, 'small_molecule_feature.csv')
    small_molecule_evidence_csv = os.path.join(output_dir, 'small_molecule_evidence.csv')

    small_molecule_table.to_csv(small_molecule_csv, index=False)
    small_molecule_feature_table.to_csv(small_molecule_feature_csv, index=False)
    small_molecule_evidence_table.to_csv(small_molecule_evidence_csv, index=False)

    print(f"Saved CSV files to {output_dir}")

    return small_molecule_csv, small_molecule_feature_csv, small_molecule_evidence_csv

def mapping_create_and_run(var:str, df: pd.DataFrame):
    #csv_file_name = os.path.basename(csv_file).split('.')[0]

    """with open('mapping/template/mapping_template.ttl', 'r') as f:
        mapping_template = f.read()

    mapping_template = mapping_template.replace("CSV_FILE_PLACEHOLDER", csv_file)

    with open(f'mapping/tmp/{csv_file_name}.ttl', 'w') as f:
        f.write(mapping_template)"""

    # print("Created mapping_small_molecule.ttl")

    print("Running morph-KGC...")

    config = f"""
    [CONFIGURATION]
    # INPUT
    na_values=#N/A,N/A,#N/A N/A,n/a,NA,<NA>,#NA,NULL,null,NaN,nan,None
    
    # LOGS
    logging_level={LOGS_LEVEL}
    logs_file=
    
    [DataSource]
    mappings: mapping/template/mapping_template.ttl
    """

    os.makedirs('kg', exist_ok=True)

    try:
        morph_kg = morph_kgc.materialize(config, {var:df})
        kg_path = f"kg/{var}.ttl"
        base = "http://metaboKG.com/data/annotation/"

        morph_kg.bind("MS", MS)
        morph_kg.bind("prop", PROP)
        morph_kg.bind("specData", "http://metaboKG.com/data/spectrum/")
        morph_kg.bind("sourceData", "http://metaboKG.com/data/sourceFile/")
        morph_kg.bind("scanData", "http://metaboKG.com/data/scan/")
        morph_kg.bind("class", "http://metaboKG.com/schema/class/")
        morph_kg.serialize(kg_path, format="turtle", base=base)
        print("Materialization completed successfully.")
    except Exception as e:
        print(f"Error during materialization: {e}")
        sys.exit(1)



if __name__ == "__main__":
    mztab_file = 'massive-ftp.ucsd.edu/MSV000097301/ccms_result/skin2 DATA.mzTab'
    mzTab_dfs = mzTab_to_csv(mztab_file)
    for var, mzTab_df in mzTab_dfs.items():
        mapping_create_and_run(var, mzTab_df)
        break
        