"""Count the KG version 2 entities shown by the plot_kg_v2_*.py scripts.

Queries the Virtuoso endpoint and prints the values to copy into
    plot_kg_v2_massive_entity_counts.py  (DATA, "KG v2" column)
    plot_kg_v2_entity_counts_by_db.py    (DATA)
and, with --json, writes them to a file.

Usage (Virtuoso running, see mapping/load_to_virtuoso.py):
    python mapping/plot/kg_v2_counts.py [--endpoint URL] [--json counts.json]

Definitions:
- samples are reached from a repository catalog: catalog dcat:dataset
  dataset, dataset dcat:distribution raw file, raw file prov:wasDerivedFrom
  sample (SIO:001050);
- cellular organisms are the distinct sources of those samples
  (sample prov:wasDerivedFrom source); a source shared by two databases is
  counted in both;
- MassIVE/GNPS features are the features not derived from a MetaboLights /
  Metabolomics Workbench annotation file (FBMN and METABOLOMICS-SNETS-MZMINE
  jobs; the MZMINE features have no software, so prov:wasAssociatedWith
  would miss them);
- MassIVE/GNPS molecular annotations are the prov:hadMember of the jobs of
  the GNPS catalog; MetaboLights / Metabolomics Workbench ones derive from a
  feature of an annotation file of a study of their catalog;
- papers are dct:BibliographicResource referencing a dataset of the catalog
  (MassIVE and GNPS catalogs together for MassIVE / GNPS);
- MSn spectra (MS:1000580) are those of GNPS jobs only: the MassIVE scans
  matched by spectrum_match.ttl are not typed;
- tasks are the dcat:dataset of the GNPS, MetaboLights and Metabolomics
  Workbench catalogs: GNPS jobs (gnps_job/<task_id>) and the MetaboLights /
  Metabolomics Workbench studies, which play the job's role (one processing
  of the data producing the features and annotations).
"""

import argparse
import csv
import io
import json
import time
import urllib.parse
import urllib.request

PREFIXES = """
PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX dct: <http://purl.org/dc/terms/>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX SIO: <http://semanticscience.org/resource/SIO_>
PREFIX MBS: <https://ns.inria.fr/metaboKG/schema/>
PREFIX MS: <http://purl.obolibrary.org/obo/MS_>
"""
CATALOG = "https://ns.inria.fr/metaboKG/data/catalog/"

# database -> catalogs (local names under CATALOG)
DATABASES = {
    "MassIVE / GNPS": ["MassIVE", "GNPS"],
    "MetaboLights": ["MetaboLights"],
    "Metabolomics Workbench": ["MetabolomicsWorkbench"],
}

# Each pattern binds ?x, the entity counted (COUNT DISTINCT ?x).
GNPS_ANNOTATION = f"""
  <{CATALOG}GNPS> dcat:dataset ?job .
  ?job prov:hadMember ?x .
  ?x a MBS:MolecularAnnotation ."""

MASSIVE_PATTERNS = {
    "MSn spectrum": "?x a MS:1000580 .",
    "consensus spectrum": "?x a MS:1003067 .",
    "feature": """
  ?x a MBS:Feature .
  FILTER NOT EXISTS { ?x prov:wasDerivedFrom ?file . ?file a dcat:Distribution }""",
    "molecular annotation": GNPS_ANNOTATION,
    "sample": f"""
  <{CATALOG}MassIVE> dcat:dataset ?ds .
  ?ds dcat:distribution ?raw .
  ?raw prov:wasDerivedFrom ?x .
  ?x a SIO:001050 .""",
    "spectrum cluster": "?x a MS:1003265 .",
    "library spectrum": "?x a MS:1003172 .",
    "cellular organism": f"""
  <{CATALOG}MassIVE> dcat:dataset ?ds .
  ?ds dcat:distribution ?raw .
  ?raw prov:wasDerivedFrom ?s .
  ?s a SIO:001050 ;
     prov:wasDerivedFrom ?x .""",
}


def by_db_patterns(catalogs: list[str]) -> dict[str, str]:
    values = "VALUES ?cat { " + " ".join(f"<{CATALOG}{c}>" for c in catalogs) + " }"
    if "GNPS" in catalogs:
        annotation = GNPS_ANNOTATION
    else:
        annotation = f"""
  {values}
  ?cat dcat:dataset ?study .
  ?study dcat:distribution ?file .
  ?feature prov:wasDerivedFrom ?file ;
           a MBS:Feature .
  ?x prov:wasDerivedFrom ?feature ;
     a MBS:MolecularAnnotation ."""
    samples = f"""
  {values}
  ?cat dcat:dataset ?ds .
  ?ds dcat:distribution ?raw .
  ?raw prov:wasDerivedFrom ?s .
  ?s a SIO:001050 ."""
    return {
        "molecular annotation": annotation,
        "sample": samples.replace("?s", "?x"),
        # GNPS jobs for MassIVE / GNPS (MassIVE datasets are not tasks)
        "task": "\n  " + (f"<{CATALOG}GNPS>" if "GNPS" in catalogs
                         else f"<{CATALOG}{catalogs[0]}>") + " dcat:dataset ?x .",
        "paper": f"""
  {values}
  ?cat dcat:dataset ?ds .
  ?ds dct:isReferencedBy ?x .
  ?x a dct:BibliographicResource .""",
        "cellular organism": samples + "\n  ?s prov:wasDerivedFrom ?x .",
    }


def count(endpoint: str, pattern: str) -> int:
    query = PREFIXES + f"SELECT (COUNT(DISTINCT ?x) AS ?n) WHERE {{{pattern}\n}}"
    url = endpoint + "?" + urllib.parse.urlencode({"query": query})
    request = urllib.request.Request(url, headers={"Accept": "text/csv"})
    with urllib.request.urlopen(request, timeout=3600) as response:
        rows = list(csv.DictReader(io.StringIO(response.read().decode())))
    return int(rows[0]["n"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--endpoint", default="http://localhost:8890/sparql")
    parser.add_argument("--json", help="also write the counts to this file")
    args = parser.parse_args()

    counts: dict[str, dict] = {"massive": {}, "by_db": {}}
    print("# plot_kg_v2_massive_entity_counts.py, KG v2")
    for entity, pattern in MASSIVE_PATTERNS.items():
        start = time.time()
        counts["massive"][entity] = n = count(args.endpoint, pattern)
        print(f"{entity:<22} {n:>12_}   ({time.time() - start:.0f} s)", flush=True)

    print("\n# plot_kg_v2_entity_counts_by_db.py")
    for db, catalogs in DATABASES.items():
        values = {e: count(args.endpoint, p) for e, p in by_db_patterns(catalogs).items()}
        counts["by_db"][db] = values
        print(f'"{db}": [{", ".join(f"{v:_}" for v in values.values())}],', flush=True)

    if args.json:
        with open(args.json, "w") as f:
            json.dump(counts, f, indent=1)


if __name__ == "__main__":
    main()
