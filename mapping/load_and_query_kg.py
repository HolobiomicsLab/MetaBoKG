"""Load mapping/kg/*.ttl into a Jena Fuseki dataset and run competency queries.

- Default endpoint: http://localhost:3030/metabokg (override with FUSEKI_URL env var).
- Source files come from mapping/kg/, Graph/Schema/ and the selected ontology
  files (prov-o, sio, ms, dcat3). Two upload modes (--mode):
    * merged (default): every source file is parsed into a single rdflib Graph
      (de-duplicates triples), serialized to mapping/merged.ttl and PUT as the
      default graph (<https://ns.inria.fr/metaboKG/>) via GSP. Jena can also
      load the produced TTL directly.
    * per-file: each source file is PUT as its own named graph
      <https://ns.inria.fr/metaboKG/source/<posix-path>> via GSP. Files that
      disappear from the source list are DELETEd from the dataset. Requires
      Fuseki to be configured with tdb2:unionDefaultGraph true for the bundled
      competency queries (no GRAPH clauses) to see the data.
- Only the per-file mode skips files whose (path, size, mtime) already match
  the state in .loaded_files.json (next to this script) and DELETEs named
  graphs for files that disappeared. The merged mode ignores that state and
  always re-uploads.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

#import pandas as pd
import requests
from rdflib import Graph as RDFGraph
from tqdm import tqdm

KG_DIR = Path("mapping") / "kg"
SCHEMA_DIR = Path("Graph") / "Schema"
ONTOLOGY_DIR = Path("Ontology")
ONTOLOGY_FILES = [
    ONTOLOGY_DIR / "prov-o.ttl",
    ONTOLOGY_DIR / "sio.owl",
    ONTOLOGY_DIR / "ms.owl",
    ONTOLOGY_DIR / "dcat3.ttl",
]
STATE_FILE = Path(__file__).resolve().parent / ".loaded_files.json"
MERGED_TTL_PATH = Path("mapping") / "merged.ttl"

DEFAULT_FUSEKI = "http://localhost:3030/metabokg"
MERGED_GRAPH_IRI = "https://ns.inria.fr/metaboKG/"
PER_FILE_GRAPH_PREFIX = "https://ns.inria.fr/metaboKG/"

RDFLIB_FORMAT_BY_SUFFIX = {
    ".ttl": "turtle",
    ".nt": "nt",
    ".n3": "n3",
    ".owl": "xml",
    ".rdf": "xml",
    ".xml": "xml",
    ".jsonld": "json-ld",
}

CONTENT_TYPE_BY_SUFFIX = {
    ".ttl": "text/turtle",
    ".nt": "application/n-triples",
    ".n3": "text/n3",
    ".owl": "application/rdf+xml",
    ".rdf": "application/rdf+xml",
    ".xml": "application/rdf+xml",
    ".jsonld": "application/ld+json",
}


COMPETENCY_QUERIES: dict[str, str] = {
    # ------------------------------------------------------------------
    # CQ1. Biological & chemical classes overrepresented in samples
    #      from a given organism / biome.
    #
    # Variant: shows, per organism (NCBITaxon) and per biome (ENVO), the
    # top chemical-class annotations (CF class) by frequency. The caller
    # can read the highest-ranking ones as "overrepresented" in that group.
    # ------------------------------------------------------------------
    "CQ1_classes_by_organism_biome": """
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX SIO:  <http://semanticscience.org/resource/SIO_>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX class: <https://ns.inria.fr/metaboKG/schema/class/>

SELECT ?organism ?biome ?cfClassLabel (COUNT(DISTINCT ?annotation) AS ?nAnnotations)
WHERE {
  ?annotation a class:MolecularAnnotation ;
              SIO:000675 ?uai ;
              SIO:000008 ?cfClass .
  ?cfClass    SIO:000223 class:CF_Class ;
              prov:value ?cfClassLabel .

  ?sample     SIO:000675 ?uai ;
              prov:wasDerivedFrom ?source .

  OPTIONAL {
    ?source SIO:000068 ?biome .
    FILTER(STRSTARTS(STR(?biome), "http://purl.obolibrary.org/obo/ENVO_"))
  }
  OPTIONAL {
    ?source a ?organism .
    FILTER(STRSTARTS(STR(?organism), "http://purl.obolibrary.org/obo/NCBITaxon_"))
  }
}
GROUP BY ?organism ?biome ?cfClassLabel
ORDER BY DESC(?nAnnotations)
LIMIT 25
""",
    # ------------------------------------------------------------------
    # CQ2. Compounds exclusively detected in a specific environmental material.
    #
    # Returns library compounds (with InChIKey) seen in at least one sample
    # whose source has a given ENVO material *and* never in samples
    # with a different ENVO material. The "given material" is a parameter:
    # we list, per material, its exclusive compounds.
    # ------------------------------------------------------------------
    "CQ2_compounds_exclusive_to_material": """
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX SIO:  <http://semanticscience.org/resource/SIO_>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX MS:   <http://purl.obolibrary.org/obo/MS_>
PREFIX class: <https://ns.inria.fr/metaboKG/schema/class/>

SELECT ?material ?compoundLabel (COUNT(DISTINCT ?sample) AS ?nSamples)
WHERE {
  # Compound seen in some sample with material ?material
  ?annotation a class:MolecularAnnotation ;
              SIO:000675 ?uai ;
              SIO:000008 ?librarySpec .
  ?librarySpec a MS:1003172 ;
               rdfs:label ?compoundLabel .

  ?sample SIO:000675 ?uai ;
          prov:wasDerivedFrom ?source .
  ?source SIO:000068 ?material .
  FILTER(STRSTARTS(STR(?material), "http://purl.obolibrary.org/obo/ENVO_"))

  # Exclusivity: no other ENVO material has this compound
  FILTER NOT EXISTS {
    ?annotation2 a class:MolecularAnnotation ;
                 SIO:000675 ?uai2 ;
                 SIO:000008 ?librarySpec .
    ?sample2 SIO:000675 ?uai2 ;
             prov:wasDerivedFrom ?source2 .
    ?source2 SIO:000068 ?material2 .
    FILTER(STRSTARTS(STR(?material2), "http://purl.obolibrary.org/obo/ENVO_"))
    FILTER(?material2 != ?material)
  }
}
GROUP BY ?material ?compoundLabel
ORDER BY ?material DESC(?nSamples)
LIMIT 50
""",
    # ------------------------------------------------------------------
    # CQ3. Is the chemical diversity of detected metabolites associated
    #      with age or life stage?
    #
    # For each life-stage class, returns the average number of distinct
    # chemical classes (NPC pathway) per sample. Higher avg => higher
    # chemical diversity in that life stage.
    # ------------------------------------------------------------------
    "CQ3_chem_diversity_by_lifestage": """
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX SIO:  <http://semanticscience.org/resource/SIO_>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX NPC:  <https://w3id.org/emi/npc#>
PREFIX class: <https://ns.inria.fr/metaboKG/schema/class/>

SELECT ?lifeStage
       (AVG(?nClasses) AS ?avgChemDiversity)
       (COUNT(DISTINCT ?sample) AS ?nSamples)
WHERE {
  {
    SELECT ?sample ?lifeStage (COUNT(DISTINCT ?pathwayLabel) AS ?nClasses)
    WHERE {
      ?sample     SIO:000675 ?uai ;
                  prov:wasDerivedFrom ?source .
      ?source     SIO:000008 ?lifeStage .
      FILTER(STRSTARTS(STR(?lifeStage),
        "https://ns.inria.fr/metaboKG/schema/class/")
        || STRSTARTS(STR(?lifeStage), "http://purl.obolibrary.org/obo/NCIT_"))

      ?annotation a class:MolecularAnnotation ;
                  SIO:000675 ?uai ;
                  SIO:000008 ?pathway .
      ?pathway    SIO:000223 NPC:Pathway ;
                  prov:value ?pathwayLabel .
    }
    GROUP BY ?sample ?lifeStage
  }
}
GROUP BY ?lifeStage
ORDER BY DESC(?avgChemDiversity)
""",
    # ------------------------------------------------------------------
    # CQ4. How does analog-search scoring vary across mass-spectrometry
    #      instruments?
    #
    # Joins each annotation's MQScore with the acquisition instrument
    # (mass_spectrometer linked via the experimental protocol on the
    # same UAI) and aggregates score statistics.
    # ------------------------------------------------------------------
    "CQ4_score_by_instrument": """
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX SIO:  <http://semanticscience.org/resource/SIO_>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX MS:   <http://purl.obolibrary.org/obo/MS_>
PREFIX class: <https://ns.inria.fr/metaboKG/schema/class/>

SELECT ?instrument
       (COUNT(?score) AS ?nScores)
       (AVG(?score)   AS ?avgScore)
       (MIN(?score)   AS ?minScore)
       (MAX(?score)   AS ?maxScore)
WHERE {
  ?annotation a class:MolecularAnnotation ;
              SIO:000675 ?uai ;
              prov:hasPrimarySource ?result .
  ?result     prov:had_member ?mqscore .
  ?mqscore    a class:MQScore ;
              prov:value ?score .

  ?protocol   a SIO:001043 ;
              SIO:000675 ?uai ;
              SIO:000008 ?spectrometer .
  ?spectrometer a ?instrument .
  FILTER(STRSTARTS(STR(?instrument), "http://purl.obolibrary.org/obo/MS_"))
}
GROUP BY ?instrument
ORDER BY DESC(?nScores)
""",
    # ------------------------------------------------------------------
    # CQ5. Overlap between pathway-based annotations (NPC pathway)
    #      and chemical (ChemOnt/CF) annotations on the same spectrum,
    #      and consistency of the two classification systems.
    #
    # For each spectrum (here represented by the UAI / annotation),
    # we pair the CF-class label with the NPC-pathway label.
    # Counts of (CF, NPC) co-occurrences give the consistency map.
    # ------------------------------------------------------------------
    "CQ5_cf_vs_npc_consistency": """
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX SIO:  <http://semanticscience.org/resource/SIO_>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX NPC:  <https://w3id.org/emi/npc#>
PREFIX class: <https://ns.inria.fr/metaboKG/schema/class/>

SELECT ?cfClassLabel ?npcPathwayLabel (COUNT(DISTINCT ?annotation) AS ?nAnnotations)
WHERE {
  ?annotation a class:MolecularAnnotation ;
              SIO:000008 ?cfClass , ?npcPathway .

  ?cfClass    SIO:000223 class:CF_Class ;
              prov:value ?cfClassLabel .

  ?npcPathway SIO:000223 NPC:Pathway ;
              prov:value ?npcPathwayLabel .
}
GROUP BY ?cfClassLabel ?npcPathwayLabel
ORDER BY DESC(?nAnnotations)
LIMIT 50
""",
}


# ---------------------------------------------------------------------------
# State (which files have already been loaded)
# ---------------------------------------------------------------------------

def load_state() -> dict[str, dict]:
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text())
    except json.JSONDecodeError:
        print(f"[warn] {STATE_FILE} is corrupted, ignoring it.", file=sys.stderr)
        return {}


def save_state(state: dict[str, dict]) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True))


def file_fingerprint(p: Path) -> dict:
    st = p.stat()
    return {"size": st.st_size, "mtime": int(st.st_mtime)}


# ---------------------------------------------------------------------------
# Fuseki helpers
# ---------------------------------------------------------------------------

def ensure_dataset(fuseki_url: str) -> None:
    """Make sure the dataset exists on the Fuseki server.

    fuseki_url is .../<dataset>. If a GET on it 404s we create it
    via the admin API as a TDB2 dataset.
    """
    base, _, ds_name = fuseki_url.rstrip("/").rpartition("/")
    if not ds_name:
        return

    r = requests.get(f"{base}/$/datasets/{ds_name}", timeout=10)
    if r.status_code == 200:
        return
    if r.status_code != 404:
        r.raise_for_status()

    print(f"[setup] Creating dataset '{ds_name}' on {base} ...")
    r = requests.post(
        f"{base}/$/datasets",
        params={"dbName": ds_name, "dbType": "tdb2"},
        timeout=30,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(
            f"Failed to create dataset {ds_name}: {r.status_code} {r.text}"
        )


def rdflib_format_for(path: Path) -> str:
    return RDFLIB_FORMAT_BY_SUFFIX.get(path.suffix.lower(), "turtle")


def merge_into_rdflib_graph(files: list[Path]) -> RDFGraph:
    """Parse every file into a single rdflib Graph (de-duplicates triples)."""
    g = RDFGraph()
    for p in tqdm(files, unit="file", desc="Parsing into rdflib"):
        try:
            g.parse(p.as_posix(), format=rdflib_format_for(p))
        except Exception as e:  # noqa: BLE001
            print(f"[warn] failed to parse {p}: {e}", file=sys.stderr)
    return g


def upload_default_graph(fuseki_url: str, payload: bytes) -> None:
    """Replace the default graph with payload (Turtle, PUT semantics)."""
    gsp = f"{fuseki_url.rstrip('/')}/data"
    r = requests.put(
        gsp,
        params={"default": ""},
        data=payload,
        headers={"Content-Type": "text/turtle; charset=utf-8"},
        timeout=3600,
    )
    if r.status_code >= 400:
        raise RuntimeError(
            f"Upload of merged graph failed ({r.status_code}): {r.text[:500]}"
        )


def content_type_for(path: Path) -> str:
    return CONTENT_TYPE_BY_SUFFIX.get(path.suffix.lower(), "text/turtle")


def per_file_graph_iri(path: Path) -> str:
    return PER_FILE_GRAPH_PREFIX + path.as_posix()


def upload_named_graph(
    fuseki_url: str, payload: bytes, graph_iri: str, content_type: str
) -> None:
    """Replace a named graph with payload (PUT semantics)."""
    gsp = f"{fuseki_url.rstrip('/')}/data"
    r = requests.put(
        gsp,
        params={"graph": graph_iri},
        data=payload,
        headers={"Content-Type": f"{content_type}; charset=utf-8"},
        timeout=3600,
    )
    if r.status_code >= 400:
        raise RuntimeError(
            f"Upload to <{graph_iri}> failed ({r.status_code}): {r.text[:500]}"
        )


def compact_dataset(fuseki_url: str) -> None:
    base, _, ds_name = fuseki_url.rstrip("/").rpartition("/")
    if not ds_name:
        return
    r = requests.post(
        f"{base}/$/compact/{ds_name}",
        params={"deleteOld": "true"},
        timeout=3600,
    )
    if r.status_code >= 400:
        raise RuntimeError(
            f"Compact of {ds_name} failed ({r.status_code}): {r.text[:500]}"
        )


def delete_named_graph(fuseki_url: str, graph_iri: str) -> None:
    gsp = f"{fuseki_url.rstrip('/')}/data"
    r = requests.delete(gsp, params={"graph": graph_iri}, timeout=600)
    if r.status_code not in (200, 204, 404):
        raise RuntimeError(
            f"Delete of <{graph_iri}> failed ({r.status_code}): {r.text[:500]}"
        )


def run_query(fuseki_url: str, sparql: str) -> dict:
    r = requests.post(
        f"{fuseki_url.rstrip('/')}/sparql",
        data={"query": sparql},
        headers={"Accept": "application/sparql-results+json"},
        timeout=600,
    )
    r.raise_for_status()
    return r.json()


# ---------------------------------------------------------------------------
# Pretty-print SPARQL JSON results as a small text table
# ---------------------------------------------------------------------------

def print_results(name: str, result: dict, max_rows: int = 25) -> None:
    head = result.get("head", {}).get("vars", [])
    rows = result.get("results", {}).get("bindings", [])

    print(f"\n--- {name} ({len(rows)} row(s)) ---")
    if not rows:
        print("  (no results)")
        return

    def cell(binding: dict, var: str) -> str:
        b = binding.get(var)
        if b is None:
            return ""
        return str(b.get("value", ""))

    widths = {v: max(len(v), *(len(cell(r, v)) for r in rows[:max_rows])) for v in head}
    sep = "  "
    print(sep.join(v.ljust(widths[v]) for v in head))
    print(sep.join("-" * widths[v] for v in head))
    for r in rows[:max_rows]:
        print(sep.join(cell(r, v).ljust(widths[v]) for v in head))
    if len(rows) > max_rows:
        print(f"  ... ({len(rows) - max_rows} more rows truncated)")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fuseki",
        default=os.environ.get("FUSEKI_URL", DEFAULT_FUSEKI),
        help=f"Fuseki dataset URL (default: {DEFAULT_FUSEKI}, env: FUSEKI_URL)",
    )
    parser.add_argument(
        "--mode",
        choices=("merged", "per-file"),
        default="merged",
        help=(
            "Upload strategy. 'merged' (default): merge into one TTL and PUT "
            "to the default graph. 'per-file': PUT each source TTL to its own "
            "named graph."
        ),
    )
    parser.add_argument(
        "--skip-load",
        action="store_true",
        help="Skip the loading step and only run the competency queries.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-upload everything even if no source file changed.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=2,
        help="Parallel upload workers in per-file mode (default: 4).",
    )
    args = parser.parse_args()

    fuseki_url = args.fuseki.rstrip("/")
    print(f"[info] Fuseki URL: {fuseki_url}")

    if not args.skip_load:
        ensure_dataset(fuseki_url)

        source_files: list[Path] = []
        source_files += sorted(SCHEMA_DIR.glob("*.ttl"))
        source_files += [Path("mapping/kg/redu_metadata.ttl")]
        # for _, row in pd.read_csv("test/data/metadata_with_links.csv").iterrows():
        #     path = KG_DIR / f"{row['pmid']}_{row['task_id']}.ttl"
        #     if path.exists():
        #         source_files.append(path)
        source_files += sorted(KG_DIR.glob("*.ttl"))
        
        for p in ONTOLOGY_FILES:
            if p.exists():
                source_files.append(p)
            else:
                print(f"[warn] ontology file not found: {p}", file=sys.stderr)

        print(
            f"[info] Found {len(source_files)} source file(s) "
            f"({sum(1 for p in source_files if p.is_relative_to(KG_DIR))} kg, "
            f"{sum(1 for p in source_files if p.is_relative_to(SCHEMA_DIR))} schema, "
            f"{sum(1 for p in source_files if p in ONTOLOGY_FILES)} ontology)"
        )

        if args.mode == "merged":
            merged = merge_into_rdflib_graph(source_files)
            n_triples = len(merged)
            print(f"[info] Merged graph has {n_triples} unique triples.")

            print(f"[info] Serializing merged graph to {MERGED_TTL_PATH} ...")
            MERGED_TTL_PATH.parent.mkdir(parents=True, exist_ok=True)
            merged.serialize(
                destination=MERGED_TTL_PATH.as_posix(),
                format="turtle",
                base=MERGED_GRAPH_IRI,
                encoding="utf-8",
            )
            payload = MERGED_TTL_PATH.read_bytes()

            print(
                f"[info] Uploading merged graph as default graph "
                f"(<{MERGED_GRAPH_IRI}>) ..."
            )
            upload_default_graph(fuseki_url, payload)
            print("[info] Upload complete.")

        else:  # per-file
            state = load_state()
            prev_fingerprints = (
                state.get("source_files", {})
                if state.get("mode") == "per-file"
                else {}
            )
            fingerprints = {
                p.as_posix(): file_fingerprint(p) for p in source_files
            }

            if args.force:
                to_upload = list(fingerprints)
                to_delete: list[str] = []
            else:
                to_upload = [
                    path for path, fp in fingerprints.items()
                    if prev_fingerprints.get(path) != fp
                ]
                to_delete = [
                    path for path in prev_fingerprints
                    if path not in fingerprints
                ]

            if not to_upload and not to_delete:
                print("[info] No source file changed; skipping upload.")
            else:
                if state.get("mode") != "per-file":
                    state = {
                        "mode": "per-file",
                        "graph_prefix": PER_FILE_GRAPH_PREFIX,
                        "source_files": dict(prev_fingerprints),
                    }
                state.setdefault("source_files", {})
                state_lock = threading.Lock()

                for path in to_delete:
                    iri = per_file_graph_iri(Path(path))
                    print(f"[info] Removing stale graph <{iri}>")
                    delete_named_graph(fuseki_url, iri)
                    state["source_files"].pop(path, None)
                    save_state(state)

                def upload_one(path: str) -> None:
                    p = Path(path)
                    iri = per_file_graph_iri(p)
                    upload_named_graph(
                        fuseki_url,
                        p.read_bytes(),
                        iri,
                        content_type_for(p),
                    )
                    with state_lock:
                        state["source_files"][path] = fingerprints[path]
                        save_state(state)

                BATCH_SIZE = 20
                completed = 0
                with tqdm(
                    total=len(to_upload),
                    unit="file",
                    desc="Uploading per-file",
                ) as pbar:
                    for start in range(0, len(to_upload), BATCH_SIZE):
                        batch = to_upload[start:start + BATCH_SIZE]
                        with ThreadPoolExecutor(
                            max_workers=max(1, args.workers)
                        ) as ex:
                            futures = [ex.submit(upload_one, p) for p in batch]
                            for fut in as_completed(futures):
                                fut.result()
                                pbar.update(1)
                                completed += 1
                        if completed % BATCH_SIZE == 0:
                            print(
                                f"[info] Compacting dataset after "
                                f"{completed} files ..."
                            )
                            compact_dataset(fuseki_url)

                print(
                    "[info] per-file upload complete. Make sure Fuseki is "
                    "configured with tdb2:unionDefaultGraph true so the "
                    "competency queries can see the data without GRAPH clauses."
                )

    # -----------------------------------------------------------------
    # Competency queries
    # -----------------------------------------------------------------
    print("\n[info] Running competency queries ...")
    for name, sparql in COMPETENCY_QUERIES.items():
        try:
            t0 = time.time()
            res = run_query(fuseki_url, sparql)
            dt = time.time() - t0
            print(f"\n[{name}] executed in {dt:.2f}s")
            print_results(name, res)
        except Exception as e:  # noqa: BLE001
            print(f"\n[{name}] FAILED: {e}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
