import json
import re
import sys
import morph_kgc
import numpy as np
from pyteomics import mztab
import pandas as pd
import os
from isatools import isatab
from rdflib import Graph
import xml.etree.ElementTree as ET

from utils.config import bind_graph

#MS = "http://purl.obolibrary.org/obo/MS_"
#PROP = "http://metaboKG.com/schema/property/"
MAPPING_FOLDER = "mapping/rml/"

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


def build_kg_uri_link_df(
    df: pd.DataFrame, value_col: str, separator: str = "|"
) -> pd.DataFrame:
    """Create a dataframe linking kg_uri to exploded values from `value_col`."""
    return build_link_df(df, "SML_ID", value_col, separator)


def split_key_column(df):
    # Create a new DataFrame to store the split results
    split_data = []

    for _, row in df.iterrows():
        key = row["key"]
        value = row["value"]

        # Split by hyphen to get the levels
        parts = key.split("-")

        # Initialize a dictionary for this row
        row_dict = {"value": value}

        # Process each part
        for i, part in enumerate(parts):
            level_key = f"level{i + 1}"

            # Check if part ends with a number in brackets (e.g., "[1]")
            match = re.search(r"^(.+?)\[(\d+)\]$", part)

            if match:
                # Extract the name and number
                name = match.group(1)
                number = match.group(2)

                # Add both the name and number columns
                row_dict[level_key] = name
                row_dict[f"{level_key}_number"] = number
            else:
                # Regular part without brackets
                row_dict[level_key] = part
                # Ensure number column exists with NaN
                if f"{level_key}_number" not in row_dict:
                    row_dict[f"{level_key}_number"] = None

        split_data.append(row_dict)

    # Create DataFrame from split data
    split_df = pd.DataFrame(split_data)

    # Reorder columns: level1, level1_number, level2, level2_number, etc., then value
    ordered_cols = []
    max_levels = max([len(key.split("-")) for key in df["key"]])

    for i in range(1, max_levels + 1):
        if f"level{i}" in split_df.columns:
            ordered_cols.append(f"level{i}")
            ordered_cols.append(f"level{i}_number")

    ordered_cols.append("value")

    # Reorder the DataFrame
    split_df = split_df[ordered_cols]

    return split_df


def mzTab2_to_dfs(
    mztab_df: mztab.MzTab,
    metadata: pd.DataFrame,
    id: str,
    file_path: str = "",
    download_url: str = "",
    catalog_meta: dict | None = None,
) -> dict[str, pd.DataFrame]:
    """Parse an mzTab file and return joined DataFrames.

    Adds a kg_uri column to each mzTab dataframe (small molecule, feature, evidence)
    composed of the corresponding ID (SML_ID / SMF_ID / SME_ID) suffixed with
    the provided unique string `st` and prefixed by the annotation base URI.

    Also builds a ``source`` DataFrame representing the mzTab file as a
    ``dcat:Distribution``, with one row per ms_run referenced in the metadata,
    and a ``catalog`` DataFrame representing the MassIVE ``dcat:Dataset``.
    """
    # Extract tables
    small_molecule_table: pd.DataFrame = mztab_df.small_molecule_table  # type: ignore
    small_molecule_feature_table: pd.DataFrame = mztab_df.small_molecule_feature_table  # type: ignore
    small_molecule_evidence_table: pd.DataFrame = mztab_df.small_molecule_evidence_table  # type: ignore

    if (
        small_molecule_table is None
        or small_molecule_feature_table is None
        or small_molecule_evidence_table is None
    ):
        print(
            "Error: mzTab file must contain both small molecule and small molecule feature tables."
        )
        sys.exit(1)

    # Add data_id column for provenance
    small_molecule_table["data_id"] = id
    small_molecule_feature_table["data_id"] = id
    small_molecule_evidence_table["data_id"] = id

    # Build link dataframes (multi-value columns)
    small_molecule_links: dict[str, pd.DataFrame] = {}
    for col in small_molecule_table.columns:
        if (
            col not in ["SML_ID", "data_id"]
            and not col.startswith("abundance")
            and not col.startswith("opt_")
        ):
            if col == "adduct_ions":
                small_molecule_links[col] = build_kg_uri_link_df(
                    small_molecule_table, col
                )
            else:
                if small_molecule_table[col].astype(str).str.contains("|").any():
                    small_molecule_links[col] = build_kg_uri_link_df(
                        small_molecule_table, col, separator="|"
                    )
                else:
                    small_molecule_links[col] = small_molecule_table[
                        ["data_id", "SML_ID", col]
                    ].dropna()

    sub_sm_df = small_molecule_table[
        ["SML_ID", "SMF_ID_REFS", "theoretical_neutral_mass", "reliability"]
    ]
    # sub_sm_df = sub_sm_df.explode(['SMF_ID_REFS','theoretical_neutral_mass','reliability'])

    # -------------------------
    # Build references (SML -> SMF -> SME)
    # -------------------------
    # small_molecule_table links SML_ID to (possibly multiple) SMF IDs
    small_molecule_table["SMF_ID_REFS"] = (
        small_molecule_table["SMF_ID_REFS"].astype(str).str.split("|")
    )
    SML_ref = small_molecule_table[["data_id", "SML_ID", "SMF_ID_REFS"]].explode(
        "SMF_ID_REFS"
    )
    SML_ref["SMF_ID_REFS"] = pd.to_numeric(SML_ref["SMF_ID_REFS"], errors="coerce")

    # small_molecule_feature_table links SMF_ID to (possibly multiple) SME IDs
    small_molecule_feature_table["SME_ID_REFS"] = (
        small_molecule_feature_table["SME_ID_REFS"].astype(str).str.split("|")
    )
    SMF_ref = small_molecule_feature_table[
        ["data_id", "SMF_ID", "SME_ID_REFS"]
    ].explode("SME_ID_REFS")
    SMF_ref["SME_ID_REFS"] = pd.to_numeric(SMF_ref["SME_ID_REFS"], errors="coerce")

    # Merge SML->SMF with SMF->SME
    references = pd.merge(
        SML_ref,
        SMF_ref,
        left_on=["data_id", "SMF_ID_REFS"],
        right_on=["data_id", "SMF_ID"],
        how="left",
    )

    spectra_ref = small_molecule_evidence_table[["SME_ID", "spectra_ref"]].copy()

    spectra_ref["spectra_ref"] = spectra_ref["spectra_ref"].astype(str).str.split("|")
    spectra_ref = spectra_ref[["SME_ID", "spectra_ref"]].explode("spectra_ref")

    # print(spectra_ref.head())
    spectra_ref[["ms_run", "scan"]] = spectra_ref["spectra_ref"].str.extract(
        r"ms_run\[(\d+)\].*scan=(\d+)"
    )
    small_molecule_evidence_table.drop("spectra_ref", axis=1, inplace=True)
    # references.drop('spectra_ref', axis=1, inplace=True)

    references = pd.merge(
        references,
        spectra_ref,
        left_on=["SME_ID_REFS"],
        right_on=["SME_ID"],
        how="left",
    )

    sub_sm_df = pd.merge(
        sub_sm_df,
        references[["SMF_ID_REFS", "SME_ID"]].drop_duplicates(),
        left_on=["SMF_ID_REFS"],
        right_on=["SMF_ID_REFS"],
        how="left",
    )

    def split_and_strip(value):
        if pd.isna(value):
            return []
        items = [item.strip() for item in str(value).split("|")]
        return items

    sub_sm_df.drop(["SML_ID", "SMF_ID_REFS"], axis=1, inplace=True)
    sub_sm_df["theoretical_neutral_mass"] = sub_sm_df["theoretical_neutral_mass"].apply(
        split_and_strip
    )
    sub_sm_df["reliability"] = sub_sm_df["reliability"].apply(split_and_strip)
    sub_sm_df = sub_sm_df.explode(["theoretical_neutral_mass", "reliability"])

    # references = references.drop(columns=['SMF_ID_REFS', 'SME_ID_REFS'])

    small_molecule_evidence_table = pd.merge(
        small_molecule_evidence_table,
        references[["SML_ID", "SME_ID", "SMF_ID_REFS"]].drop_duplicates(),
        left_on=["SME_ID"],
        right_on=["SME_ID"],
    )

    small_molecule_evidence_table = pd.merge(
        small_molecule_evidence_table,
        sub_sm_df,
        left_on=["SME_ID"],
        right_on=["SME_ID"],
    )

    small_molecule_evidence_table["software"] = metadata[
        (metadata["level1"] == "software") & (metadata["level1_number"] == "1")
    ]["value"].iloc[0][0]

    small_molecule_evidence_table.drop_duplicates(inplace=True)

    # -------------------------
    # Build source / DCAT dataframe
    # -------------------------
    software_name = ""
    sw_rows = metadata[
        (metadata["level1"] == "software") & (metadata["level1_number"] == "1")
    ]
    if not sw_rows.empty:
        sw_val = sw_rows["value"].iloc[0]
        software_name = sw_val[0] if isinstance(sw_val, list) else str(sw_val)

    ms_run_rows = metadata[
        (metadata["level1"] == "ms_run") & (metadata["level2"] == "location")
    ]

    file_basename = os.path.basename(file_path) if file_path else ""

    if not ms_run_rows.empty:
        source_records = [
            {
                "id": id,
                "file": file_basename,
                "download_url": download_url,
                "software": software_name,
                "ms_run_url": str(row["value"]),
            }
            for _, row in ms_run_rows.iterrows()
        ]
    else:
        source_records = [
            {
                "id": id,
                "file": file_basename,
                "download_url": download_url,
                "software": software_name,
                "ms_run_url": "",
            }
        ]

    source_df = pd.DataFrame(source_records)

    # -------------------------
    # Build catalog / dcat:Dataset dataframe from MassIVE API response
    # -------------------------
    if catalog_meta is None:
        catalog_meta = {}

    catalog_df = pd.DataFrame([{
        "id":          catalog_meta.get("id", id),
        "title":       catalog_meta.get("title", ""),
        "description": catalog_meta.get("description", ""),
        "species":     catalog_meta.get("species", ""),
        "instrument":  catalog_meta.get("instrument", ""),
        "dataset_url": catalog_meta.get(
            "dataset_url",
            f"https://massive.ucsd.edu/ProteoSAFe/dataset.jsp?accession={id}",
        ),
    }])

    return {
        "small_molecule_evidence": small_molecule_evidence_table,
        "references": references,
        "small_molecule_feature": small_molecule_feature_table,
        "metadata": metadata,
        "source": source_df,
        "catalog": catalog_df,
    }


def mzTab1_to_dfs(
    mztab_df: mztab.MzTab, metadata: pd.DataFrame, id: str
) -> dict[str, pd.DataFrame]:
    # df = _parse_mztab1_small_molecule_table(mztab1_file)
    small_molecule_table: pd.DataFrame = mztab_df.small_molecule_table  # type: ignore
    if small_molecule_table is None:
        print(
            "Error: mzTab file must contain both small molecule and small molecule feature tables."
        )
        sys.exit(1)

    small_molecule_table["data_id"] = id

    small_molecule_table["SML_ID"] = pd.Series(range(1, len(small_molecule_table) + 1))

    mandatory_cols = [
        "identifier",
        "chemical_formula",
        "smiles",
        "inchi_key",
        "description",
        "exp_mass_to_charge",
        "calc_mass_to_charge",
        "uri",
        "charge",
        "retention_time",
        "identification_method",
        "taxid",
        "species",
        "database",
        "database_version",
        "reliability",
        "spectra_ref",
        "search_engine",
        "modifications",
    ]
    for col in mandatory_cols:
        if col not in small_molecule_table.columns:
            small_molecule_table[col] = None

    return {"mztab1_small_molecule": small_molecule_table, "metadata": metadata}


def maf_to_dfs(maf_file: str, data_id: str) -> dict[str, pd.DataFrame]:
    df = pd.read_csv(maf_file, sep="\t")
    df["data_id"] = data_id
    df["SML_ID"] = pd.Series(range(1, len(df) + 1))

    return {"maf_data": df}


def gnps_to_dfs(file: str, data_id: str) -> dict[str, pd.DataFrame]:
    df = pd.read_csv(file, sep="\t", nrows=10, na_values=['', ' '])

    df.rename(columns={"#Scan#": "scan"}, inplace=True)
    
    df["dataset"] = df['full_CCMS_path'].str.split('/').str[0]
    df["featureID"] = df['scan']
    df["processingID"] = 'XCMS0'

    df['Chromatography'] = np.where(df['Ion_Source'].str.contains('-'), 
                                df['Ion_Source'].str.split('-').str[0], 
                                '')
    df['Ion_Source'] = df['Ion_Source'].str.split('-').str[-1]

    if 'mgf' in df['SpectrumFile'][0]: # FBMN
        df['SearchType'] = 'FBMN'
        df["AnnotationID"] = df['SearchType'] + '0'
    else: # Molecular network
        df['SearchType'] = 'MolecularNetowrking'
        df["AnnotationID"] = df['SearchType'] + '0'

    

    #if 'molecular_formula' not in df.columns:
    #    df['molecular_formula'] = None

    return {"gnps_data": df}


def sirius_to_dfs(file: str, data_id: str) -> dict[str, pd.DataFrame]:
    files_mapping = [
        {
            "dataset_id": "canopus_formula_summary",
            "file": "canopus_formula_summary.tsv",
            "mapping": "sirius_canopus_formula.ttl",
        },
        {
            "dataset_id": "canopus_structure_summary",
            "file": "canopus_structure_summary.tsv",
            "mapping": "sirius_canopus_structure.ttl",
        },
        {
            "dataset_id": "formula_identifications",
            "file": "formula_identifications.tsv",
            "mapping": "sirius_formula_identifications.ttl",
        },
        {
            "dataset_id": "structure_identifications",
            "file": "structure_identifications.tsv",
            "mapping": "sirius_structure_identifications.ttl",
        },
    ]

    SIRIUS_mapping = ""
    data = {}

    for row in files_mapping:
        path = f"{file}/{row['file']}"
        if os.path.exists(path):
            df = pd.read_csv(path, sep="\t")
            df["data_id"] = data_id

            with open(f"{MAPPING_FOLDER}{row['mapping']}") as f:
                SIRIUS_mapping += f.read()
                SIRIUS_mapping += "\n"

            data[row['dataset_id']] = df

    with open(f"{MAPPING_FOLDER}SIRIUS.ttl", 'w') as f:
        f.write(SIRIUS_mapping)

    return data

def isatab_to_dfs(isatab_path: str, data_id: str) -> dict[str, dict]:
    print(f"Parsing ISA-Tab file: {isatab_path}")
    with open(isatab_path) as fp:
        investigation = isatab.load(fp)

    isa_dict: dict = investigation.to_ld()  # type: ignore

    """tmp_dir = os.path.join("mapping", "tmp")
    os.makedirs(tmp_dir, exist_ok=True)
    tmp_path = os.path.join(tmp_dir, "isa-tab.json")
    with open(tmp_path, "w") as fp:
        json.dump(isa_dict, fp, indent=2)"""

    return {"isa-tab": isa_dict}

def pan_redu_gnps(redu_path:str, mp_paths:list[str], data_id:str):
    panredu_df = pan_redu_to_dfs(redu_path,data_id)['pan_redu']
    mp_df = metabolite_propagation(mp_paths,data_id)

    print('Metadata and metabolite propagation read')

    mp_df['title'] = 'identification_part_0'
    mp_df['filepath'] = mp_df['full_CCMS_path'].str.split('/').str[1:].str.join('/')

    panredu_df['filepath'] = panredu_df['USI'].str.split(':').str[2]

    mp_df_indexed = mp_df[['data_id','SpectrumID','filepath']].set_index('filepath')
    panredu_df_indexed = panredu_df[['filepath','ATTRIBUTE_DatasetAccession','row_id']].set_index('filepath')

    print('Merging Metadata and metabolite propagation...')

    gnps_panredu_df = mp_df_indexed.join(panredu_df_indexed,how="inner").reset_index()

    #gnps_panredu_df = pd.merge(mp_df[['data_id','SpectrumID','filepath']], panredu_df[['filepath','ATTRIBUTE_DatasetAccession','row_id']], on="filepath")

    SIRIUS_mapping = ""
    files_mapping = ['GNPS.ttl','PanRedu.ttl','Link_GNPS_PanRedu.ttl']

    for rml in files_mapping:
        path = f"{MAPPING_FOLDER}{rml}"
        with open(path) as f:
            SIRIUS_mapping += f.read()
            SIRIUS_mapping += "\n"


    with open(f"{MAPPING_FOLDER}PanRedu_GNPS.ttl", 'w') as f:
        f.write(SIRIUS_mapping)

    return {'gnps_panredu':gnps_panredu_df}

    return {'pan_redu': panredu_df, 'gnps_data':mp_df,'gnps_panredu':gnps_panredu_df}

def pan_redu_to_dfs(redu_path: str, data_id: str) -> dict[str, pd.DataFrame]:
    print(f"Parsing Pan-ReDu file: {redu_path}")

    df = pd.read_csv(redu_path, sep='\t',nrows=10, na_values='missing value')

    #df.dropna(axis=1,how='all',inplace=True)

    """df['NCBITaxonomy'] = 'http://purl.obolibrary.org/obo/NCBITaxon_' + df['NCBITaxonomy'].str.split('|').str[0]

    df['MassSpectrometer'] = df['MassSpectrometer'].str.split('|').str[1]
    df['MassSpectrometer'] = df['MassSpectrometer'].str.replace('MS:', namespaces['MS'])

    for col, mapping in panredu_map.items():
        df[col] = df[col].map(mapping)"""
    

    df['MassSpectrometer'] = df['MassSpectrometer'].str.split('|').str[1].fillna('MS:1000463')

    df['Polarity'] = df['IonizationSourceAndPolarity'].str.extract(r'\((.*?)\)')

    df['IonizationSource'] = df['IonizationSourceAndPolarity'].str.replace(r'\s*\(.*?\)', '', regex=True).fillna('unknown')

    #df["data_id"] = data_id
    #df["row_id"] = pd.Series(range(1, len(df) + 1))

    nodes_values = {
        'iri_source' : ['NCBITaxonomy','Country','ENVOEnvironmentBiomeIndex','ENVOEnvironmentMaterialIndex','BiologicalSex','LifeStage','HealthStatus','AgeInYears'],
        'iri_protocol' : ["MassSpectrometer", "IonizationSourceAndPolarity", "ChromatographyAndPhase","SampleCollectionDateandTime","SampleExtractionMethod","InternalStandardsUsed","classification"]
    }

    for key,value in nodes_values.items():
        #df[key] = df[value].fillna("").astype(str).agg("_".join, axis=1)
        df[key] = df[value].apply(lambda x: '_'.join(x.dropna().astype(str)), axis=1)

    # Build a stable key for each unique protocol combination per dataset.
    # Rows sharing the same (dataset, MassSpectrometer, IonizationSourceAndPolarity,
    # ChromatographyAndPhase) will produce the same protocol_key → same URI in RML.
    # If ALL protocol fields are empty/null, protocol_key is set to None so morph-KGC
    # skips the template entirely and does not create the Protocol node.
    # protocol_value_cols = ["MassSpectrometer", "IonizationSourceAndPolarity", "ChromatographyAndPhase"]
    # protocol_cols = ["ATTRIBUTE_DatasetAccession"] + protocol_value_cols

    # all_na_mask = df[protocol_value_cols].isna().all(axis=1)
    # key_strings = df[protocol_cols].fillna("").astype(str).agg("_".join, axis=1)
    # hashes = pd.util.hash_pandas_object(key_strings, index=False) % (10**10)
    # # Where all value cols were NaN keep pd.NA; elsewhere store the compact hash.
    # df["protocol_key"] = hashes.where(~all_na_mask).astype("Int64")

    #validator(df, 'run')

    return {'pan_redu': df}

def metabolite_propagation(folders: list[str],data_id:str):
    all_dataframes = []
    folder = 'test/data/ProteoSAFe-MOLECULAR-LIBRARYSEARCH-V2-308b3393-download_all_identifications'

    for folder in folders:
        file = folder.replace('ProteoSAFe-','')
        file = f'test/data/{folder}/{file}-main.tsv'
        
        df = gnps_to_dfs(file,data_id)['gnps_data']
        

        return df
        #df = pd.read_csv(file, sep='\t', nrows=10000)

        df['local_file'] = df['SpectrumFile'].str.replace('temp/','', regex=False)

        upload_mappings = []
        xml_file = f'{folder}params.xml'
        tree = ET.parse(xml_file)
        root = tree.getroot()
        for param in root.findall('parameter'):
            if param.get('name') == 'upload_file_mapping':
                upload_mappings.append(param.text)
        
        data = []
        for mapping in upload_mappings:
            local_file, full_path = mapping.split('|')
            
            match = re.search(r'(MSV\d+)', full_path)
            if match:
                massive_id = match.group(1)
                #filename = full_path
                data.append({'MASSIVEID': massive_id, 'local_file':local_file})
    
        params_df = pd.DataFrame(data)

        df_identifications = pd.merge(df,params_df, on='local_file')
        all_dataframes.append(df_identifications)
    df = pd.concat(all_dataframes)
    return df


def mapping_create_and_run(
    name: str, template: str, dfs: dict[str, pd.DataFrame | dict]
):
    kg_path = f"mapping/kg/{name}"
    if os.path.exists(kg_path):
        os.remove(kg_path)
    else:
        os.makedirs("kg", exist_ok=True)

    if isinstance(next(iter(dfs.values())), pd.DataFrame):  # dataframe morph-kgc
        config = f"""
        [CONFIGURATION]
        # INPUT
        na_values=#N/A,N/A,#N/A N/A,n/a,NA,<NA>,#NA,NULL,null,NaN,nan,None,nul,missing value,not specified
        number_of_processes=4
        
        # LOGS
        logging_level={LOGS_LEVEL}
        logs_file=

        udfs=utils/udf.py
        
        [DataSource]
        mappings: {MAPPING_FOLDER}{template}
        """
        base = "http://metaboKG.com/data/annotation/"

        print("Running morph-KGC...")
        final_kg = morph_kgc.materialize(config, dfs)
        print("Kg materialized...")
    else:  # dict/json isatab
        base = "http://metaboKG.com/data/run"

        def fix_context(obj):
            if isinstance(obj, dict):
                if (
                    "@context" in obj
                    and isinstance(obj["@context"], str)
                    and obj["@context"].startswith("/")
                ):
                    obj["@context"] = [obj["@context"], {"@base": base}]

        doc = dfs["isa-tab"]
        fix_context(doc)
        final_kg = Graph()
        final_kg.parse(data=json.dumps(doc), format="json-ld")
        #print(len(final_kg))



    final_kg = bind_graph(final_kg)

    final_kg.serialize(kg_path, format="turtle", base=base)
    print("RDF graph serialized")


def router(file, id, download_url: str = "", catalog_meta: dict | None = None):
    if file.endswith(".mzTab") or file.endswith(".mztab"):
        print(f"Parsing mzTab file: {file}")
        mztab_df = mztab.MzTab(file)

        metadata = split_key_column(
            pd.DataFrame(mztab_df.metadata.items(), columns=["key", "value"])
        )
        mztab_version = str(
            metadata[(metadata["level2"] == "version")]["value"].iloc[0]
        )

        if mztab_version.startswith("1"):
            print("Detected mzTab version 1.x")
            return mzTab1_to_dfs(mztab_df, metadata, id), "mzTab1.ttl"
        elif mztab_version.startswith("2"):
            print("Detected mzTab version 2.x")
            return (
                mzTab2_to_dfs(
                    mztab_df,
                    metadata,
                    id,
                    file_path=file,
                    download_url=download_url,
                    catalog_meta=catalog_meta,
                ),
                "mzTab2.ttl",
            )
        else:
            print(f"Unsupported mzTab version: {mztab_version}")
            sys.exit(1)

    elif file.endswith(".tsv"):
        if "gnps" in file or 'MOLECULAR-LIBRARYSEARCH' in file:
            return gnps_to_dfs(file, id), "GNPS.ttl"
        elif "redu" in file.lower():
            #mp_folder = ['ProteoSAFe-MOLECULAR-LIBRARYSEARCH-V2-308b3393-download_all_identifications']
            #return pan_redu_gnps(file, mp_folder,id), "PanRedu_GNPS.ttl"
            return pan_redu_to_dfs(file,id), "PanRedu.ttl"
        else:
            return maf_to_dfs(file, id), "maf.ttl"
    elif file.endswith(".txt"):
        return isatab_to_dfs(file, id), "isaTab_small.ttl"
    elif "sirius" in str(file).lower():
        print(f"Parsing SIRIUS folder: {file}")
        return sirius_to_dfs(file, id), "SIRIUS.ttl"
    else:
        print(f"Unsupported file format: {file}")
        sys.exit(1)


def process_file(
    file: str,
    id: str,
    materialize: bool = True,
    save: bool = True,
    rewrite: bool = False,
    download_url: str = "",
    catalog_meta: dict | None = None,
) -> None:
    kg_name = f"Annotation_{id}.ttl"

    print(f"Processing file {file} with id {id}...")
    if 'link' in id:
        mp_folder = ['ProteoSAFe-MOLECULAR-LIBRARYSEARCH-V2-308b3393-download_all_identifications']
        dfs, template = pan_redu_gnps(file, mp_folder,id), "Link_GNPS_PanRedu.ttl"
    else: 
        dfs, template = router(file, id, download_url=download_url, catalog_meta=catalog_meta)
    if save:
        folder_path = f"mapping/csv_output/{id}"
        os.makedirs(folder_path, exist_ok=True)
        for var, df in dfs.items():
            if isinstance(df, dict):
                csv_path = f"{folder_path}/{var}.json"
                with open(csv_path, "w") as fp:
                    json.dump(df, fp, indent=2)
            else:
                csv_path = f"{folder_path}/{var}.csv"
                df.to_csv(csv_path, index=False)
            print(f"Saved {var} to {csv_path}")
    if materialize:
        mapping_create_and_run(kg_name, template, dfs)
