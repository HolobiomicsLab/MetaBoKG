import sys

import pandas as pd

namespaces = {
        "MS": "http://purl.obolibrary.org/obo/MS_",
        "SIO": "http://semanticscience.org/resource/SIO_",
        "oboInOwl": "http://www.geneontology.org/formats/oboInOwl#",
        "prov": "http://www.w3.org/ns/prov#",
        "MSIO": "http://purl.obolibrary.org/obo/MSIO_",
        "AFO": "http://purl.allotrope.org/ontologies/result#",
        "NCIT": "http://purl.obolibrary.org/obo/NCIT_",
        "OBI": "http://purl.obolibrary.org/obo/OBI_",
        "prop": "http://metaboKG.com/schema/property/",
        "specData": "http://metaboKG.com/data/spectrum/",
        "source": "http://metaboKG.com/data/source/",
        "feature": "http://metaboKG.com/data/feature/",
        "scanData": "http://metaboKG.com/data/scan/",
        "runData": "http://metaboKG.com/data/run/",
        "class": "http://metaboKG.com/schema/class/",
        "CHMO": "http://purl.obolibrary.org/obo/CHMO_",
        "GENEPIO": "http://purl.obolibrary.org/obo/GENEPIO_",
        "EFO" : "http://www.ebi.ac.uk/efo/EFO_",
        "CHEBI" : "http://purl.obolibrary.org/obo/CHEBI_"
    }

def bind_graph(g):
    for prefix, uri in namespaces.items():
        g.bind(prefix, uri)
    return g

std_col = {
    "run": ['date','batch_id','solvent','sample_type','sample_id','biological_replicate','technical_replicate','sample', 'time_injection', 'file_name','ionisation_polarity']
}

def validator(df: pd.DataFrame, type:str):
    unmatched = std_col[type]

    for el in df.columns:
        try:
            unmatched.remove(el)
        except ValueError:
            pass
    if len(unmatched) == 0:
        return True
    
    print(f"Cols {unmatched} not present in the DataFrame")
    print(f'Cols in the DataFrame {df.columns}')
    sys.exit(0)


SampleExtractionMethod = {
    ""
}