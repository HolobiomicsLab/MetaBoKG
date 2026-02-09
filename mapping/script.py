import re
import sys
import morph_kgc
from pyteomics import mztab
import pandas as pd
import os
from typing import Iterable
from isatools import isatab

MS = "http://purl.obolibrary.org/obo/MS_"
PROP = "http://metaboKG.com/schema/property/"

LOGS_LEVEL = "NOTSET"


def build_link_df(
    df: pd.DataFrame,
    id_col: str,
    value_col: str,
    separator: str = "|",
) -> pd.DataFrame:
    """Create a dataframe linking identifiers to exploded values from `value_col`."""
    out = df[["data_id", id_col, value_col]].copy()

    def _split_values(value: object) -> list[str]:
        if isinstance(value, list):
            return value
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return []
        return str(value).split(separator)

    out[value_col] = out[value_col].apply(_split_values)
    out[value_col] = out[value_col].apply(
        lambda x: list({i.strip() for i in x if i is not None and i.strip() != "null"})
    )
    out = out.explode(value_col)

    out = out.dropna()
    out = out.drop_duplicates()
    return out


def build_kg_uri_link_df(df: pd.DataFrame, value_col: str, separator: str = "|") -> pd.DataFrame:
    """Create a dataframe linking kg_uri to exploded values from `value_col`."""
    return build_link_df(df, "SML_ID", value_col, separator)


def build_indexed_value_df(
    df: pd.DataFrame,
    id_cols: list[str],
    prefix: str,
    value_name: str,
    index_name: str,
) -> pd.DataFrame:
    cols = [col for col in df.columns if col.startswith(prefix)]
    if not cols:
        return pd.DataFrame(columns=[*id_cols, index_name, value_name])
    out = df[id_cols + cols].melt(
        id_vars=id_cols,
        value_vars=cols,
        var_name=index_name,
        value_name=value_name,
    )
    return out.dropna()

def _select_first_column(df: pd.DataFrame, candidates: Iterable[str]) -> str | None:
    for col in candidates:
        if col in df.columns:
            return col
    return None

def _normalize_assay_columns(df: pd.DataFrame) -> pd.DataFrame:
    normalized = {col: col.strip() for col in df.columns}
    return df.rename(columns=normalized)

def _extract_isatab_sample_name(df: pd.DataFrame) -> pd.Series:
    sample_col = _select_first_column(
        df,
        ["Sample Name", "Assay Name", "Extract Name", "Source Name"]
    )
    if sample_col is None:
        return pd.Series([None] * len(df), name="sample_name")
    return df[sample_col].astype(str).rename("sample_name")

def _build_single_value_df(df: pd.DataFrame, data_id: str, sample_name: pd.Series, value_col: str) -> pd.DataFrame:
    out = pd.DataFrame({
        "data_id": data_id,
        "sample_name": sample_name,
        value_col: df[value_col]
    })
    return out.dropna()

def split_key_column(df):
    # Create a new DataFrame to store the split results
    split_data = []
    
    for _, row in df.iterrows():
        key = row['key']
        value = row['value']
        
        # Split by hyphen to get the levels
        parts = key.split('-')
        
        # Initialize a dictionary for this row
        row_dict = {'value': value}
        
        # Process each part
        for i, part in enumerate(parts):
            level_key = f'level{i+1}'
            
            # Check if part ends with a number in brackets (e.g., "[1]")
            match = re.search(r'^(.+?)\[(\d+)\]$', part)
            
            if match:
                # Extract the name and number
                name = match.group(1)
                number = match.group(2)
                
                # Add both the name and number columns
                row_dict[level_key] = name
                row_dict[f'{level_key}_number'] = number
            else:
                # Regular part without brackets
                row_dict[level_key] = part
                # Ensure number column exists with NaN
                if f'{level_key}_number' not in row_dict:
                    row_dict[f'{level_key}_number'] = None
        
        split_data.append(row_dict)
    
    # Create DataFrame from split data
    split_df = pd.DataFrame(split_data)
    
    # Reorder columns: level1, level1_number, level2, level2_number, etc., then value
    ordered_cols = []
    max_levels = max([len(key.split('-')) for key in df['key']])
    
    for i in range(1, max_levels + 1):
        if f'level{i}' in split_df.columns:
            ordered_cols.append(f'level{i}')
            ordered_cols.append(f'level{i}_number')
    
    ordered_cols.append('value')
    
    # Reorder the DataFrame
    split_df = split_df[ordered_cols]
    
    return split_df


def mzTab_to_csv(mztab_file, id: str):
    """Parse an mzTab file and return joined DataFrames.

    Adds a kg_uri column to each mzTab dataframe (small molecule, feature, evidence)
    composed of the corresponding ID (SML_ID / SMF_ID / SME_ID) suffixed with
    the provided unique string `st` and prefixed by the annotation base URI.
    """
    print(f"Parsing mzTab file: {mztab_file}")
    mztab_df = mztab.MzTab(mztab_file)

    metadata = split_key_column(pd.DataFrame(mztab_df.metadata.items(), columns=['key', 'value']))

    # Extract tables
    small_molecule_table: pd.DataFrame = mztab_df.small_molecule_table # type: ignore
    small_molecule_feature_table: pd.DataFrame = mztab_df.small_molecule_feature_table # type: ignore
    small_molecule_evidence_table: pd.DataFrame = mztab_df.small_molecule_evidence_table # type: ignore

    if small_molecule_table is None or small_molecule_feature_table is None or small_molecule_evidence_table is None:
        print("Error: mzTab file must contain both small molecule and small molecule feature tables.")
        sys.exit(1)

    # Add data_id column for provenance
    small_molecule_table['data_id'] = id
    small_molecule_feature_table['data_id'] = id
    small_molecule_evidence_table['data_id'] = id
    
    # Build link dataframes (multi-value columns)
    small_molecule_links: dict[str, pd.DataFrame] = {}
    for col in small_molecule_table.columns:
        if col not in ["SML_ID",'data_id'] and not col.startswith('abundance') and not col.startswith('opt_'):
            if col == 'adduct_ions':
                small_molecule_links[col] = build_kg_uri_link_df(small_molecule_table, col)
            else:
                if small_molecule_table[col].astype(str).str.contains('|').any():
                    small_molecule_links[col] = build_kg_uri_link_df(small_molecule_table, col, separator="|")
                else:
                    small_molecule_links[col] = small_molecule_table[["data_id", "SML_ID", col]].dropna()

    sub_sm_df = small_molecule_table[['SML_ID','SMF_ID_REFS','theoretical_neutral_mass','reliability']]
    sub_sm_df = sub_sm_df.explode(['SMF_ID_REFS','theoretical_neutral_mass','reliability'])



    # -------------------------
    # Build references (SML -> SMF -> SME)
    # -------------------------
    # small_molecule_table links SML_ID to (possibly multiple) SMF IDs
    small_molecule_table['SMF_ID_REFS'] = small_molecule_table['SMF_ID_REFS'].astype(str).str.split('|')
    SML_ref = small_molecule_table[['data_id', 'SML_ID', 'SMF_ID_REFS']].explode('SMF_ID_REFS')
    SML_ref['SMF_ID_REFS'] = pd.to_numeric(SML_ref['SMF_ID_REFS'], errors='coerce')

    # small_molecule_feature_table links SMF_ID to (possibly multiple) SME IDs
    small_molecule_feature_table['SME_ID_REFS'] = small_molecule_feature_table['SME_ID_REFS'].astype(str).str.split('|')
    SMF_ref = small_molecule_feature_table[['data_id', 'SMF_ID', 'SME_ID_REFS']].explode('SME_ID_REFS')
    SMF_ref['SME_ID_REFS'] = pd.to_numeric(SMF_ref['SME_ID_REFS'], errors='coerce')

    # Merge SML->SMF with SMF->SME
    references = pd.merge(
        SML_ref,
        SMF_ref,
        left_on=['data_id', 'SMF_ID_REFS'],
        right_on=['data_id', 'SMF_ID'],
        how='left'
    )

    spectra_ref = small_molecule_evidence_table[['SME_ID','spectra_ref']].copy()

    spectra_ref['spectra_ref'] = spectra_ref['spectra_ref'].astype(str).str.split("|")
    spectra_ref = spectra_ref[['SME_ID','spectra_ref']].explode('spectra_ref')

    #print(spectra_ref.head())
    spectra_ref[['ms_run', 'scan']] = spectra_ref['spectra_ref'].str.extract(
    r'ms_run\[(\d+)\].*scan=(\d+)'
)
    small_molecule_evidence_table.drop('spectra_ref', axis=1, inplace=True)
    #references.drop('spectra_ref', axis=1, inplace=True)

    references = pd.merge(
        references,
        spectra_ref,
        left_on=['SME_ID_REFS'],
        right_on=['SME_ID'],
        how='left'
    )

    #references = references.drop(columns=['SMF_ID_REFS', 'SME_ID_REFS'])

    small_molecule_evidence_table = pd.merge(
        small_molecule_evidence_table,
        references[['SME_ID', 'SMF_ID_REFS']].drop_duplicates(),
        left_on=['SME_ID'],
        right_on=['SME_ID'],
    )

    small_molecule_evidence_table = pd.merge(
        small_molecule_evidence_table,
        sub_sm_df,
        left_on=['SMF_ID_REFS'],
        right_on=['SMF_ID_REFS'],
    )

    small_molecule_evidence_table['software'] = metadata[(metadata['level1'] == 'software') & (metadata['level1_number'] == '1')]['value'].iloc[0][0]

    return {
        "small_molecule_evidence": small_molecule_evidence_table,
        "references": references,
        "small_molecule_feature":small_molecule_feature_table,
        'metadata':metadata
    }

def mztab1_to_dfs(mztab1_file: str, data_id: str) -> dict[str, pd.DataFrame]:
    #df = _parse_mztab1_small_molecule_table(mztab1_file)
    df = mztab.MzTab(mztab1_file)
    small_molecule_table: pd.DataFrame = df.small_molecule_table # type: ignore
    if small_molecule_table is None:
        print("Error: mzTab file must contain both small molecule and small molecule feature tables.")
        sys.exit(1)
    
    small_molecule_table["data_id"] = data_id

    """mapping = {
        "mztab1_small_molecule_identifier": "identifier",
        "mztab1_small_molecule_chemical_formula": "chemical_formula",
        "mztab1_small_molecule_smiles": "smiles",
        "mztab1_small_molecule_inchi_key": "inchi_key",
        "mztab1_small_molecule_description": "description",
        "mztab1_small_molecule_uri": "uri",
        "mztab1_small_molecule_charge": "charge",
        "mztab1_small_molecule_exp_mass_to_charge": "exp_mass_to_charge",
        "mztab1_small_molecule_search_engine": "search_engine",
    }

    out: dict[str, pd.DataFrame] = {}
    for name, col in mapping.items():
        if col in df.columns:
            out[name] = df[["data_id", col]].dropna()"""

    rt_df = build_kg_uri_link_df(small_molecule_table, "retention_time", separator="|")
        #rt_df = rt_df.rename(columns={"SML_ID": "identifier"})
        #out["mztab1_small_molecule_retention_time"] = rt_df

    return {
        "mztab1_small_molecule": small_molecule_table,
        "mztab1_small_molecule_retention_time": rt_df
    }

def maf_to_dfs(maf_file: str, data_id: str) -> dict[str, pd.DataFrame]:
    df = pd.read_csv(maf_file, sep="\t")
    df["data_id"] = data_id

    mapping = {
        "maf_database_identifier": "database_identifier",
        "maf_chemical_formula": "chemical_formula",
        "maf_smiles": "smiles",
        "maf_inchi": "inchi",
        "maf_metabolite_identification": "metabolite_identification",
        "maf_uri": "uri",
        "maf_charge": "charge",
        "maf_mass_to_charge": "mass_to_charge",
        "maf_retention_time": "retention_time",
        "maf_search_engine": "search_engine",
    }

    out: dict[str, pd.DataFrame] = {}
    for name, col in mapping.items():
        if col in df.columns:
            out[name] = df[["data_id", col]].dropna()

    if "modifications" in df.columns and "database_identifier" in df.columns:
        mod_base = df[["data_id", "database_identifier", "modifications"]].copy()
        mod_base = mod_base.rename(columns={"database_identifier": "SML_ID"})
        mod_df = build_kg_uri_link_df(mod_base, "modifications", separator=",")
        mod_df = mod_df.rename(columns={"SML_ID": "database_identifier"})
        out["maf_modifications"] = mod_df

    if "fragmentation" in df.columns and "database_identifier" in df.columns:
        frag_base = df[["data_id", "database_identifier", "fragmentation"]].copy()
        frag_base = frag_base.rename(columns={"database_identifier": "SML_ID"})
        frag_df = build_kg_uri_link_df(frag_base, "fragmentation", separator=",")
        frag_df = frag_df.rename(columns={"SML_ID": "database_identifier"})
        out["maf_fragmentation"] = frag_df
    return out

def isatab_to_dfs(isatab_path: str, data_id: str) -> dict[str, pd.DataFrame]:
    with open(isatab_path) as fp:
        investigation = isatab.load(fp)

    assay_tables: list[pd.DataFrame] = []
    for study in investigation.studies:
        for assay in study.assays:
            if hasattr(assay, "filename") and assay.filename:
                assay_path = os.path.join(os.path.dirname(isatab_path), assay.filename)
                if os.path.exists(assay_path):
                    assay_tables.append(_normalize_assay_columns(pd.read_csv(assay_path, sep="\t")))

    if not assay_tables:
        return {}

    assay_df = pd.concat(assay_tables, ignore_index=True)
    sample_name = _extract_isatab_sample_name(assay_df)

    column_aliases = {
        "database_identifier": ["database_identifier", "Database Identifier", "Database identifier"],
        "chemical_formula": ["chemical_formula", "Chemical Formula", "chemical formula"],
        "smiles": ["smiles", "SMILES"],
        "inchi": ["inchi", "InChI"],
        "chemical_name": ["chemical_name", "Chemical Name", "chemical name"],
        "uri": ["uri", "URI"],
        "charge": ["charge", "Charge"],
        "exp_mass_to_charge": ["exp_mass_to_charge", "exp_mass_to_charge", "Experimental m/z"],
        "retention_time": ["retention_time", "Retention Time", "retention time"],
        "identification_method": ["identification_method", "Identification Method", "search_engine"],
    }

    out: dict[str, pd.DataFrame] = {}
    for value_col, aliases in column_aliases.items():
        col = _select_first_column(assay_df, aliases)
        if col:
            out[f"isatab_{value_col}"] = _build_single_value_df(assay_df, data_id, sample_name, col)
    return out

def mapping_create_and_run(name:str, template:str, dfs: dict[str,pd.DataFrame]):
    config = f"""
    [CONFIGURATION]
    # INPUT
    na_values=#N/A,N/A,#N/A N/A,n/a,NA,<NA>,#NA,NULL,null,NaN,nan,None
    
    # LOGS
    logging_level={LOGS_LEVEL}
    logs_file=

    udfs=udf.py
    
    [DataSource]
    mappings: mapping/files/{template}
    """

    kg_path = f"kg/{name}"
    if os.path.exists(kg_path):
        os.remove(kg_path)        
    else:
        os.makedirs('kg', exist_ok=True)

    try:
        print("Running morph-KGC...")
        morph_kg = morph_kgc.materialize(config, dfs)
        
        base = "http://metaboKG.com/data/annotation/"

        morph_kg.bind("MS", MS)
        morph_kg.bind("SIO", "http://semanticscience.org/resource/SIO_")
        morph_kg.bind("oboInOwl", "http://www.geneontology.org/formats/oboInOwl#")
        morph_kg.bind("prov", "http://www.w3.org/ns/prov#")
        morph_kg.bind("MSIO", "http://purl.obolibrary.org/obo/MSIO_")
        morph_kg.bind("AFO", "http://purl.allotrope.org/ontologies/result#")
        morph_kg.bind("NCIT", "http://purl.obolibrary.org/obo/NCIT_")
        morph_kg.bind("prop", PROP)
        morph_kg.bind("specData", "http://metaboKG.com/data/spectrum/")
        morph_kg.bind("source", "http://metaboKG.com/data/source/")
        morph_kg.bind("feature", "http://metaboKG.com/data/feature/")
        morph_kg.bind("scanData", "http://metaboKG.com/data/scan/")
        morph_kg.bind("class", "http://metaboKG.com/schema/class/")
        morph_kg.serialize(kg_path, format="turtle", base=base)
        print("Materialization completed successfully.")
    except Exception as e:
        print(f"Error during materialization: {e}")
        sys.exit(1)



if __name__ == "__main__":
    materialization = True
    save = False
    id = "MSV000097301"
    #id = "MSV000096283"
    mztab_file = f'data/mz2.mztab'
    kg_name = 'Annotation_mztab2.ttl'
    template = 'mzTab2.ttl'
    #mztab_file = f'massive-ftp.ucsd.edu/v07/{id}/ccms_result/Neg_Guduchi.mzTab'
    #id = "MSV000092317"
    #mztab_file = f"/home/matthieu/Documents/ICN/MetaBoKG/mapping/massive-ftp.ucsd.edu/v06/{id}/ccms_result/R vs S PA_neg.mzTab"
    mzTab_dfs = mzTab_to_csv(mztab_file, id)
    # Example loaders for other formats
    # mztab1_dfs = mztab1_to_dfs("path/to/file.mzTab", id)
    # maf_dfs = maf_to_dfs("path/to/file.maf.tsv", id)
    # isatab_dfs = isatab_to_dfs("path/to/i_investigation.txt", id)
    # mzTab_dfs.update(mztab1_dfs)
    # mzTab_dfs.update(maf_dfs)
    # mzTab_dfs.update(isatab_dfs)
    
    # Save joined DataFrame to CSV for inspection
    if save:
        folder_path = f'mapping/csv_output/{id}'
        os.makedirs(folder_path, exist_ok=True)
        for var, mzTab_df in mzTab_dfs.items():
            csv_path = f"{folder_path}/{var}.csv"
            mzTab_df.to_csv(csv_path, index=False)
            print(f"Saved {var} to {csv_path}")

    if materialization:
        print(f'{mzTab_dfs.keys()}')
        mapping_create_and_run(kg_name, template, mzTab_dfs)
        
