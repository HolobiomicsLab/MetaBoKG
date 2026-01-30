import sys
import morph_kgc
#import requests
from pyteomics import mztab
import pandas as pd
import os

MS = "http://purl.obolibrary.org/obo/MS_"
PROP = "http://metaboKG.com/schema/property/"

LOGS_LEVEL = "DEBUG"


def build_kg_uri_link_df(df: pd.DataFrame, value_col: str) -> pd.DataFrame:
    """Create a dataframe linking kg_uri to exploded values from `value_col`."""
    out = df[["data_id","SML_ID", value_col]].copy()

    if value_col != 'adduct_ions':
        out[value_col] = out[value_col].astype(str).str.split('|')

    out[value_col]= out[value_col].apply(lambda x: list({i.strip() for i in x if i is not None and i.strip() != 'null'}))
    out = out.explode(value_col)

    out = out.dropna()
    out = out.drop_duplicates()
    return out

def mzTab_to_csv(mztab_file, id: str):
    """Parse an mzTab file and return joined DataFrames.

    Adds a kg_uri column to each mzTab dataframe (small molecule, feature, evidence)
    composed of the corresponding ID (SML_ID / SMF_ID / SME_ID) suffixed with
    the provided unique string `st` and prefixed by the annotation base URI.
    """
    print(f"Parsing mzTab file: {mztab_file}")
    mztab_df = mztab.MzTab(mztab_file)

    # base for kg URIs
    #kg_base = "http://metaboKG.com/data/annotation/"

    # Extract tables
    small_molecule_table: pd.DataFrame = mztab_df.small_molecule_table # type: ignore
    small_molecule_feature_table: pd.DataFrame = mztab_df.small_molecule_feature_table # type: ignore
    small_molecule_evidence_table: pd.DataFrame = mztab_df.small_molecule_evidence_table # type: ignore

    small_molecule_table.to_csv(f'mapping/csv_output/{id}/small_molecule_table.csv', index=False)
    small_molecule_feature_table.to_csv(f'mapping/csv_output/{id}/small_molecule_feature_table.csv', index=False)
    small_molecule_evidence_table.to_csv(f'mapping/csv_output/{id}/small_molecule_evidence_table.csv', index=False)

    # Add KG URI columns to each dataframe when the corresponding ID column exists
    if small_molecule_table is not None and 'SML_ID' in small_molecule_table.columns:
        small_molecule_table['data_id'] = id

        link_columns = [
            'database_identifier',
            'chemical_formula',
            'smiles',
            'inchi',
            'chemical_name',
            'theoretical_neutral_mass',
            'reliability',
            'uri',
            'adduct_ions'
        ]

        small_molecule_links: dict[str, pd.DataFrame] = {}
        for col in link_columns:
            small_molecule_links[col] = build_kg_uri_link_df(small_molecule_table, col)

    if small_molecule_feature_table is not None:
        small_molecule_feature_table['data_id'] = id

        small_molecule_table['SMF_ID_REFS'] = small_molecule_table['SMF_ID_REFS'].astype(str).str.split('|')
        out = small_molecule_table[['SML_ID','SMF_ID_REFS']].explode('SMF_ID_REFS')
        out['SMF_ID_REFS'] = out['SMF_ID_REFS'].astype(int)

        joined_df = pd.merge(
            out,
            small_molecule_feature_table,
            left_on='SMF_ID_REFS',
            right_on='SMF_ID',
            how='left',
            suffixes=('_SML', '_SMF')
        )

        
    if small_molecule_evidence_table is not None:
        pass

    return {"joined_table": joined_df, **{f"small_molecule_{k}": v for k, v in small_molecule_links.items()}}

def mapping_create_and_run(var:str, dfs: dict[str,pd.DataFrame]):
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

    kg_path = f"kg/{var}.ttl"
    if os.path.exists(kg_path):
        os.remove(kg_path)
    else:
        os.makedirs('kg', exist_ok=True)

    try:
        print("Running morph-KGC...")
        morph_kg = morph_kgc.materialize(config, dfs)
        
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
    materialization = True
    id = "MSV000097301"
    mztab_file = f'massive-ftp.ucsd.edu/v09/{id}/ccms_result/skin2 DATA.mzTab'
    #mztab_file = f'massive-ftp.ucsd.edu/v07/{id}/ccms_result/Neg_Guduchi.mzTab'
    mzTab_dfs = mzTab_to_csv(mztab_file, id)
    
    # Save joined DataFrame to CSV for inspection
    folder_path = f'mapping/csv_output/{id}'
    os.makedirs(folder_path, exist_ok=True)
    for var, mzTab_df in mzTab_dfs.items():
        csv_path = f"{folder_path}/{var}.csv"
        mzTab_df.to_csv(csv_path, index=False)
        print(f"Saved {var} to {csv_path}")

    sub_mztab = { k:mzTab_dfs[k] for k in [
        'small_molecule_chemical_formula',
        'small_molecule_adduct_ions',
        'small_molecule_smiles',
        'small_molecule_inchi',
        'small_molecule_chemical_name',
        'small_molecule_database_identifier',
        'small_molecule_uri'
    ]}
    if materialization:
        mapping_create_and_run(var, sub_mztab)
        