import json
import os

from isatools import isatab
import pandas as pd

from loader import build_usermeta
from mzml2isa.parsing import UserMetaLoader, convert as mzml_convert

from rdflib import Graph
from isatools.model import context


def read_metadata(file: str) -> pd.DataFrame:
    df = pd.read_csv(file, sep="\t", nrows=200)

    print(f"USI {df.loc[0, :]}")

    return df


def convert_isatab(folder, out_folder, study_id, metadata_dict):

    mzml_convert(folder, out_folder, study_id, json.dumps(metadata_dict))
    # investigation = Investigation()

    # investigation.studies.append(Study())
    # isatab.dump(investigation, 'test/')


def convert_turtle(isatab_path, out_ttl):
    BASE = "https://ns.inria.fr/metaboKG/data/run/"

    context.set_context(vocab="sio", prepend_url=BASE, include_contexts=True)

    #isatab_path = "test/data/MTBLS12820_193319"
    print(f"Parsing ISA-Tab file: {isatab_path}")
    # with open(isatab_path) as fp:
    isa = isatab.load(isatab_path)

    isa_dict: dict = isa.to_ld()  # type: ignore

    g = Graph()
    g.parse(data=isa_dict, format="json-ld", publicID=BASE)

    print(len(g))

    g.serialize(
        destination=out_ttl,
        format="turtle",
        base=BASE,
    )


if __name__ == "__main__":
    UserMetaLoader.dump_template_xlsx(os.getcwd())
    metdata_file = "test/data/redu_metadata.tsv"
    df = read_metadata(metdata_file)
    
    row = df.loc[0, :]
    metadata_dict = build_usermeta(row)
    study_id = "MSV000089817"
    mzml_folder = f"test/data/{study_id}"
    isa_folder = "utils/create_isatab/result"
    convert_isatab(mzml_folder, isa_folder, study_id, metadata_dict)

    out_turtle = "utils/create_isatab/isa.ttl"
    #convert_turtle(isa_folder, out_turtle)
