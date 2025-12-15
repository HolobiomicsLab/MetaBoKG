from email.mime import base
import morph_kgc
import pandas as pd
import time
import xml.etree.ElementTree as ET
import os
from datetime import datetime
from rdflib import Graph

from utility import (
    get_ms_level_uri,
    format_params,
    get_files_details,
    link_sources,
    get_sources,
)

MS = "http://purl.obolibrary.org/obo/MS_"
PROP = "http://metaboKG.com/schema/property/"

# path_input_template = '{}/input/{}'

LOGS_LEVEL = "WARNING"

pd.set_option("display.max_columns", None)
# pd.set_option('display.max_rows', None)
pd.set_option("display.width", 1000)


# docker run --rm -v ${pwd}:/app/ my-python-app

base_folder = "mapping/"


def graph_save(data_dict, folder, override=True):
    for subj in data_dict:
        data, base = data_dict[subj]

        print(
            f"{datetime.now().strftime('%H:%M:%S')} | Start {folder} {subj} mapping of {sum(arr.size for arr in data.values())} values..."
        )
        start_time = time.time()

        map_path = (
            f"{base_folder}mappingSource.ttl"
            if subj == "source"
            else f"{base_folder}{folder}/mapping/{subj}.ttl"
        )

        config = f"""
        [CONFIGURATION]
        # INPUT
        na_values=#N/A,N/A,#N/A N/A,n/a,NA,<NA>,#NA,NULL,null,NaN,nan,None
        
        # LOGS
        logging_level={LOGS_LEVEL}
        logs_file=
        
        [DataSource]
        mappings={map_path}
        """
        g_rdflib = morph_kgc.materialize(config, data)

        kg_path = f"{base_folder}kg/{subj}.ttl"
        if os.path.exists(kg_path) and (not override or subj == "source"):
            g_rdflib.parse(kg_path)

        g_rdflib.bind("MS", MS)
        g_rdflib.bind("prop", PROP)
        g_rdflib.bind("specData", "http://metaboKG.com/data/spectrum/")
        g_rdflib.bind("sourceData", "http://metaboKG.com/data/sourceFile/")
        g_rdflib.bind("scanData", "http://metaboKG.com/data/scan/")
        g_rdflib.bind("class", "http://metaboKG.com/schema/class/")
        g_rdflib.serialize(kg_path, format="turtle", base=base)

        execution_time = time.time() - start_time
        print(
            f"{datetime.now().strftime('%H:%M:%S')} | Finish {folder} {subj} mapping in {execution_time:.4f} seconds"
        )


def mzML_to_df(tree, file, source):
    ET.register_namespace("", "http://psi.hupo.org/ms/mzml")
    ns = {"ns": "http://psi.hupo.org/ms/mzml"}
    root = tree.getroot()

    map_cvParam = [
        {"range": ["MS:1000031"], "prop": "type", "value": "accession"},
        {
            "range": ["MS:1000511"],
            "prop": "has_ms_level",
            "choose": {"1": "ms_level_1", "2": "ms_level_2"},
        },
        {
            "range": ["MS:1000129", "MS_1000130"],
            "prop": "has_polarity",
            "value": "accession",
        },
        {"range": ["MS:1000127"], "prop": "has_representation", "value": "accession"},
        {"range": ["MS:1000504"], "prop": "has_base_peak_mz", "value": "value"},
        {"range": ["MS:1000505"], "prop": "has_base_peak_intensity", "value": "value"},
        {"range": ["MS:1000285"], "prop": "has_TIC", "value": "value"},
        {"range": ["MS:1000528"], "prop": "has_lowest_mz", "value": "value"},
        {"range": ["MS:1000527"], "prop": "has_highest_mz", "value": "value"},
        {"range": ["MS:1000579", "MS:1000580"], "prop": "type", "value": "accession"},
        {"range": ["scanID"], "prop": "scanID", "value": "id"},
        {
            "range": ["MS:1000575", "MS:1000573", "MS:1000795", "MS:1000571"],
            "prop": "has_combination",
            "value": "accession",
        },
        {"range": ["MS:1000016"], "prop": "has_start_time", "value": "value"},
        {"range": ["MS:1000512"], "prop": "has_filter", "value": "value"},
        {"range": ["MS:1000616"], "prop": "has_preset_config", "value": "value"},
        {"range": ["MS:1000927"], "prop": "has_injection_time", "value": "value"},
        {"range": ["MS:1002476"], "prop": "has_drift_time", "value": "value"},
        {"range": ["MS:1000501"], "prop": "window_lower_limit", "value": "value"},
        {"range": ["MS:1000500"], "prop": "window_upper_limit", "value": "value"},
    ]

    map_accession = {
        concept: i
        for i, cvParam in enumerate(map_cvParam)
        for concept in cvParam["range"]
    }

    dict_data = {"spectrum": [], "scan": [], "instrument": []}

    for instrumentConfiguration in root.findall(".//ns:instrumentConfiguration", ns):
        dict_data["instrument"].append(instrumentConfiguration.attrib)
        for instru_param in instrumentConfiguration.findall("ns:cvParam", ns):
            key, val = format_params(instru_param, map_accession, map_cvParam)
            dict_data["instrument"][-1][key] = val

    for spectrum in root.findall(".//ns:spectrum", ns):
        dict_data["spectrum"].append(spectrum.attrib)
        for spec_param in spectrum.findall("ns:cvParam", ns):
            key, val = format_params(spec_param, map_accession, map_cvParam)
            dict_data["spectrum"][-1][key] = val

        for scanList in spectrum.findall("ns:scanList", ns):
            dict_data["scan"].append({})
            dict_data["scan"][-1]["specIndex"] = dict_data["spectrum"][-1]["index"]

            ttl_cvParam = map_cvParam[map_accession["scanID"]]
            dict_data["scan"][-1][ttl_cvParam["prop"]] = spectrum.attrib[
                ttl_cvParam["value"]
            ][5:]
            for scan_param in scanList.findall(".//ns:cvParam", ns):
                key, val = format_params(scan_param, map_accession, map_cvParam)
                dict_data["scan"][-1][key] = val

    for subj in dict_data:
        dict_data[subj] = pd.DataFrame.from_records(dict_data[subj])
        dict_data[subj]["fileID"] = source["fileID"] * len(dict_data[subj])
        dict_data[subj]["fileName"] = source["fileName"] * len(dict_data[subj])

    col_default = [
        "specIndex",
        "scanID",
        "has_combination",
        "has_start_time",
        "has_drift_time",
        "window_lower_limit",
        "window_upper_limit",
        "has_filter",
    ]

    dict_data["scan"] = dict_data["scan"].reindex(
        columns=dict_data["scan"].columns.union(col_default), fill_value=None
    )

    return "mzML", {
        "scan": (
            {"scan": dict_data["scan"], "instrument": dict_data["instrument"]},
            "http://metaboKG.com/data/scan/",
        ),
        "spectrum": (
            {"spectrum": dict_data["spectrum"]},
            "http://metaboKG.com/data/spectrum/",
        ),
    }


def metadata_to_df(df, file, source):
    source_g.parse(source_path)
    new_source = pd.DataFrame(
        list(df["file_name"]), columns=["fileName"]
    )  # TODO to change for different metadata format
    new_source = link_sources(source_g, new_source, True)
    return "metadata", {
        "metadata": ({"metadata": df}, "http://metaboKG.com/data/sample/"),
        "source": ({"source": new_source}, "http://metaboKG.com/data/sourceFile/"),
    }


def feature_table_to_df(df, file, source):
    software_used = "1001582"  # xcms

    df = df[0:50]  # TODO limit
    columns_to_remove = [  # TODO change
        "MeOHblank1", "Processblank1", "Processblank2", "Processblank3", "Processblank4",
        "QC1", "QC2", "QC3", "QC4", "QC5", "QC6", "QC7", "QC8", "QC9",
        "SAMEA7916084", "SAMEA7916087", "SAMEA7916090", "SAMEA7916093", "SAMEA7920050",
        "SAMEA7920051", "SAMEA7920052", "SAMEA7920053", "SAMEA7920054", "SAMEA7920055",
        "SAMEA7920057", "SAMEA7920058", "SAMEA7920317", "SAMEA7920323", "SAMEA7920353",
        "SAMEA7920356", "SAMEA7920359", "SAMEA7920360", "SAMEA7920361", "SAMEA7920391",
        "SAMEA7920403", "SAMEA7927928", "SAMEA7928154", "SAMEA7928155", "SAMEA7928156",
        "SAMEA7928157", "SAMEA7928158", "SAMEA7928159", "SAMEA7951557", "SAMEA7951558",
        "SAMEA7951559", "SAMEA7951560", "SAMEA7951565", "SAMEA7951566", "SAMEA7951567",
        "SAMEA7951592", "SAMEA7951595", "SAMEA7951828", "SAMEA7951831", "SAMEA7951834",
        "SAMEA7951898", "SAMEA7951901", "SAMEA7951904", "SAMEA7951960", "SAMEA7951963",
        "SAMEA7951966", "SAMEA7952088", "SAMEA7952091", "SAMEA7952094", "SAMEA7952097",
        "SAMEA7952100", "SAMEA7952103", "SAMEA7952106", "SAMEA7952162", "SAMEA7952163",
        "SAMEA7952164", "SAMEA7952165", "SAMEA7952222", "SAMEA7952225", "SAMEA7952228",
        "SAMEA7952230", "SAMEA7952233", "SAMEA7952346", "SAMEA7952358", "SAMEA7952365",
        "SAMEA7952368", "SAMEA7953945", "SAMEA7953948", "SAMEA7954422", "SAMEA7954430",
        "SAMEA7954442", "SAMEA7954600", "SAMEA7954603", "SAMEA7954606", "SAMEA7954609",
        "SAMEA7954671", "SAMEA7954677", "SAMEA7954680", "SAMEA7954683", "SAMEA7954762",
        "SAMEA7954763", "SAMEA7954778", "SAMEA7954779", "SAMEA7954813", "SAMEA7954814",
        "SAMEA7954845", "SAMEA7954846", "SAMEA7954847", "SAMEA7954848", "SAMEA7954849",
        "SAMEA7954850", "SCQC1", "SOLVMIX1blank1"
    ]  # fmt: skip

    map_col = {  # TODO to change
        "Row_names": "Row_names",
    }

    df = df.drop(columns=columns_to_remove)
    df = df.rename(columns={"Row.names": map_col["Row_names"]})
    df = df.rename(columns={"correlation group ID": "correlation_group_ID"})

    df["ms_level"] = df["ms_level"].map(get_ms_level_uri())
    df["featID"] = df["Row_names"].str.extract(r"(\d+)").astype(int)
    df["software"] = software_used
    df["fileName"] = source["fileName"][0]
    df["fileID"] = source["fileID"][0]

    feat_df = df.filter(regex=".mzML")
    source_g.parse(source_path)
    new_source = pd.DataFrame(list(feat_df.columns), columns=["fileName"])
    new_source = link_sources(source_g, new_source)
    df = df.drop(feat_df.columns, axis=1)

    print(df.head(10))

    feat_df = pd.concat([feat_df, df["featID"]], axis=1)
    feat_df = pd.concat([feat_df, df["Row_names"]], axis=1)
    feat_df.set_index(["featID", "Row_names"], inplace=True)
    feat_df = (
        feat_df.stack(future_stack=True)
        .reset_index()
        .rename(columns={"level_0": "featID", "level_2": "mzML", 0: "value"})
    )
    feat_df.dropna(inplace=True)
    feat_df["id"] = feat_df.groupby("featID").cumcount() + 1

    mapping = new_source.set_index("originalFileName")
    feat_df["fileName"] = feat_df["mzML"].map(mapping["fileName"])
    feat_df["fileID"] = feat_df["mzML"].map(mapping["fileID"])

    new_source = new_source.dropna(subset=["not_exist"])

    return "feature_table", {
        "MS1": ({"feature": df}, "http://metaboKG.com/data/feature/"),
        "MS1_intensity": ({"intensity": feat_df}, "http://metaboKG.com/data/feature/"),
        "source": ({"source": new_source}, "http://metaboKG.com/data/sourceFile/"),
    }


def mgf_to_df(df, file, source):
    df = df.drop(["msLevel", "RTINSECONDS"], axis=1, errors="ignore")
    df[["msLevel", "RTINSECONDS", "scanNum", "scanIndex", "precMz", "precCharge"]] = df[
        "TITLE"
    ].str.extract(
        r"msLevel (\d+); retentionTime ([\d.]+); scanNum (\d+); scanIndex (\d+); precMz ([\d.]+); precCharge (\d+)"
    )

    df["msLevel"] = df["msLevel"].map(get_ms_level_uri())
    df['software'] = '1001582' # TODO to change
    df['software2'] = 'sirius' # TODO to change
    df["fileName"] = source["fileName"] * len(df)
    df["fileID"] = source["fileID"] * len(df)
    df["maxTic"] = True if "maxTic" in str(file) else None
    if "ADDUCT" not in df.columns:
        df["ADDUCT"] = None
        df["isADDUCT"] = None
    else:
        df["isADDUCT"] = df["ADDUCT"].apply(
            lambda x: "" if pd.notna(x) and x != "" else None
        )

    return "mgf", {"MS2": ({"mgf": df}, "http://metaboKG.com/data/feature/")}


def choose_file_type(file_path):
    file_name, ext = get_files_details(file_path)
    func = None
    data = None
    if ext == "txt":  # metadata or feature_table
        data = pd.read_table(file_path)
        join_col = " ".join(data.columns)
        if "sample" in join_col:
            func = metadata_to_df
        elif "mz" in join_col or "rt" in join_col:
            func = feature_table_to_df
    elif ext == "mzML":
        func = mzML_to_df
        data = ET.parse(file_path)
    elif ext == "mgf":
        data = {}
        with open(file_path, "r") as f:
            for line in f:
                line = line.strip()
                if "=" in line:
                    key, value = line.split("=", 1)
                    if key not in data:
                        data[key] = []
                    data[key].append(value)

        data = {k: v for k, v in data.items() if len(v) > 1}
        data = pd.DataFrame.from_dict(data)
        func = mgf_to_df

    if not func:
        raise Exception(f"File type not found {file_path}")

    file_id = 0
    if os.path.isfile(source_path):
        source_g.parse(source_path)

        res, max_id = get_sources(source_g)

        full_name = f"{file_name}.{ext}"
        if full_name in res["label"]:
            i = res["label"].index(full_name)
            source_dict = {"fileName": [file_name], "fileID": [res["id"][i]]}
            source_df = pd.DataFrame.from_dict(source_dict)
            return func, file_name, source_df, data

        if max_id != -1:
            file_id = max_id + 1

    source_dict = {
        "fileName": [file_name],
        "fileFormat": ["1001062"],
        "fileID": [file_id],
        "filePath": [file_path],
        "fileExt": [ext],
    }
    source_df = pd.DataFrame.from_dict(source_dict)
    print(source_df)
    source_dict = {
        "source": ({"source": source_df}, "http://metaboKG.com/data/sourceFile/")
    }
    graph_save(source_dict, None)

    return func, file_name, source_df, data


source_g = Graph()
source_path = f"{base_folder}kg/source.ttl"
# MS2_mzml = ""


def run():
    for file_index, file in enumerate(os.scandir(f"{base_folder}input")):
        if file.is_file() and file.name[0] != ".":
            print(f"{file=}")
            c_func, file_name, source, unparsed_data = choose_file_type(file.path)
            folder, data_dict = c_func(unparsed_data, file, source)
            print("folder", folder)
            graph_save(data_dict, folder)
            """elif c_func == feature_table_to_df:
                folder, data_dict = c_func(unparsed_data, file, source)
                print("folder", folder)
                graph_save(data_dict, folder)"""


if __name__ == "__main__":
    run()
