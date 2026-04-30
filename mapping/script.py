from dataclasses import dataclass, field
import glob
import json
import sys
import morph_kgc
import numpy as np
import pandas as pd
import os
from pathlib import Path


from utils.config import bind_graph
import xml.etree.ElementTree as ET


#MS = "http://purl.obolibrary.org/obo/MS_"
#PROP = "http://metaboKG.com/schema/property/"
MAPPING_FOLDER = "mapping/rml/"

LOGS_LEVEL = "WARNING"

GNPS_JOBS_DIR = Path("data_retriever/gnps_jobs")
MTBLS_DIR = Path("data_retriever/mtbls_study")
MW_DIR = Path("data_retriever/mw_study")

@dataclass
class Metadata:
    repo: str
    origin: str
    file: Path
    id: str = field(init=False)

    def __post_init__(self):
        if self.origin =='remote':
            self.id = f"{self.file.parent.name}"
        else:
            self.id = f"{self.file.stem}"


def pan_redu_to_dfs(redu_path: str, id_meta: Metadata) -> dict[str, pd.DataFrame | dict]:
    print(f"Parsing Pan-ReDu file: {redu_path}")

    df = pd.read_csv(redu_path, sep='\t',nrows=3, na_values='missing value')
    
    df['MassSpectrometer'] = df['MassSpectrometer'].str.split('|').str[1].fillna('MS:1000463')
    df['Polarity'] = df['IonizationSourceAndPolarity'].str.extract(r'\((.*?)\)')
    df['IonizationSource'] = df['IonizationSourceAndPolarity'].str.replace(r'\s*\(.*?\)', '', regex=True).fillna('unknown')

    nodes_values = {
        'iri_source' : ['NCBITaxonomy','Country','ENVOEnvironmentBiomeIndex','ENVOEnvironmentMaterialIndex','BiologicalSex','LifeStage','HealthStatus','AgeInYears'],
        # 'iri_protocol' : ["MassSpectrometer", "IonizationSourceAndPolarity", "ChromatographyAndPhase","SampleCollectionDateandTime","SampleExtractionMethod","InternalStandardsUsed","classification"]
    }

    for key,value in nodes_values.items():
        df[key] = df[value].apply(lambda x: '_'.join(x.dropna().astype(str)), axis=1)

    return {"pan_redu": df}

def gnps_to_dfs(file: str, id_meta: Metadata) -> tuple[dict[str, pd.DataFrame | dict],"FULL_GNPS.ttl"]:
    df = pd.read_csv(file, sep="\t", nrows=10, na_values=['', ' '])

    df.rename(columns={"#Scan#": "scan"}, inplace=True)
    
    #data_id = build_data_id(Path(file), id_meta)
    #df["data_id"] = data_id
    #df["dataset"] = df['full_CCMS_path'].str.split('/').str[0]
    df["featureID"] = df['scan']
    df["processingID"] = 'XCMS0'

    if 'full_CCMS_path' in df.columns:
        df['full_CCMS_path'] = df['full_CCMS_path'].str.split('/')
        df["dataset"] = df['full_CCMS_path'].str[0]
        df["ms_run"] = df['full_CCMS_path'].str[-1]

    if 'NumberHits' not in df.columns:
        df['NumberHits'] = 1

    if 'npclassifier_class' not in df.columns:
        df['npclassifier_class'] = None
        df['npclassifier_superclass'] = None
        df['class'] = None
        df['npclassifier_pathway'] = None
        df['subclass'] = None
        df['class'] = None
        df['superclass'] = None
        df['InChIKey'] = None

    df['Chromatography'] = np.where(df['Ion_Source'].str.contains('-'), 
                                df['Ion_Source'].str.split('-').str[0], 
                                '')
    df['Ion_Source'] = df['Ion_Source'].str.split('-').str[-1]


    merge_mapping = open(f"{MAPPING_FOLDER}GNPS.ttl").read() + '\n'
    if 'mgf' in df['SpectrumFile'][0]: # FBMN
        df['SearchType'] = 'FBMN'
        df["AnnotationID"] = df['SearchType'] + '0'
        
        merge_mapping += open(f"{MAPPING_FOLDER}FBMN_GPNS.ttl").read()
    else: # Molecular network
        
        df['SearchType'] = 'MolecularNetowrking'
        df["AnnotationID"] = df['SearchType'] + '0'
        merge_mapping += open(f"{MAPPING_FOLDER}MN_GPNS.ttl").read()

        
        if id_meta.origin == "remote":
            cluster_info_folder = Path(file).parent / "clusterinfo"
            cluster_info_file = next(cluster_info_folder.glob("*.clusterinfo"))
            cluster_df = pd.read_csv(cluster_info_file, sep="\t")

        


    if id_meta.origin == "remote":
        params_path = Path(file).parent / "params.xml"
        tree = ET.parse(params_path)
        root = tree.getroot()

        # Find first upload_file_mapping element
        first_mapping = root.find(".//parameter[@name='upload_file_mapping']")

        if first_mapping is not None:
            df['full_CCMS_path'] = first_mapping.text.split('|')[-1]
            df["dataset"] = df['full_CCMS_path'].str.split('/').str[0]
            df["ms_run"] = df['full_CCMS_path'].str[-1]



    
    with open(f"{MAPPING_FOLDER}FULL_GNPS.ttl", 'w') as f:
        f.write(merge_mapping)

    return {"gnps_data": df, 'cluster_info':cluster_df}, "FULL_GNPS.ttl"

def maf_to_dfs(maf_file: str, id_meta: Metadata) -> dict[str, pd.DataFrame | dict]:
    df = pd.read_csv(maf_file, sep="\t")
    #df["data_id"] = build_data_id(Path(maf_file), id_meta)
    df["SML_ID"] = pd.Series(range(1, len(df) + 1))

    return {"maf_data": df}


def mw_to_dfs(mw_file: str, id_meta: Metadata) -> dict[str, pd.DataFrame | dict]:
    with open(mw_file, "r") as fp:
        data = json.load(fp)

    #data_id = build_data_id(Path(mw_file), id_meta)
    df = pd.json_normalize(data)
    #df["data_id"] = data_id

    return {"mw_data": df}


def mapping_create_and_run(
    name: str, template: str, dfs: dict[str, pd.DataFrame | dict]
):
    kg_path = Path(f"mapping/kg/{name}")
    if kg_path.exists():
        os.remove(kg_path)
    #else:
        #os.makedirs(kg_path, exist_ok=True)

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
    print("KG materialized...")

    final_kg = bind_graph(final_kg)

    final_kg.serialize(kg_path, format="turtle", base=base)
    print(f"RDF graph serialized in {kg_path}")


def router(file, id_meta: Metadata):
    repo = id_meta.repo
    if repo == "GNPS":
        return gnps_to_dfs(file, id_meta)
    elif repo == "REDU":
        return pan_redu_to_dfs(file, id_meta), "PanRedu.ttl"
    elif repo == "MW":
        return mw_to_dfs(file, id_meta), "mw.ttl"
    elif repo == "MTBLS":
        return maf_to_dfs(file, id_meta), "maf.ttl"
    else:
        print(f"Unsupported file format: {file}")
        sys.exit(1)

def process_file(
    file: Path,
    id_meta: Metadata,
    materialize: bool = True,
    save: bool = True,
    rewrite: bool = False,
) -> None:
    dfs, template = router(file, id_meta)
    if save:
        folder_path = f"mapping/csv_output/{id_meta.repo}/{id_meta.id}"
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
        kg_name = f"{id_meta.id}.ttl"
        mapping_create_and_run(kg_name, template, dfs)

    
def iterate_local_sources(
    materialize: bool = True,
    save: bool = True,
    rewrite: bool = False,
    origin: str = "remote",
):
    processed_files: list[str] = []

    repositories = [
        #{"repo": "GNPS", "root": GNPS_JOBS_DIR, "pattern": "*/*/*.tsv"},
        {"repo": "GNPS", "root": GNPS_JOBS_DIR, "pattern": "28710400/*/*.tsv"},
        {"repo": "MTBLS", "root": MTBLS_DIR, "pattern": "*/*maf.tsv"},
        {"repo": "MW", "root": MW_DIR, "pattern": "*/*.json"},
    ]

    for repo_info in repositories:
        repo_name = repo_info["repo"]
        for file_path in repo_info["root"].glob(repo_info["pattern"]):
            if not file_path.is_file():
                continue
            id_meta = Metadata(repo_name, origin, file_path)
            print(f"Processing {id_meta.id}")
            process_file(
                file_path,
                id_meta,
                materialize=materialize,
                save=save,
                rewrite=rewrite,
            )
            processed_files.append(str(file_path))

        break

    return processed_files

def metadata_source():
    metadata_path = Path("test/data/redu_metadata.tsv")
    id_meta = Metadata("REDU", "local", metadata_path)
    process_file(metadata_path,id_meta)


if __name__ == "__main__":
    # Iterate over local GNPS, MTBLS, and MW repositories.
    # Example: python mapping/script.py
    #metadata_source()
    iterate_local_sources()
