# MetaboKG

**An analysis-centric knowledge graph resource for untargeted metabolomics.**

MetaboKG integrates the analysis outputs of the three main public metabolomics
repositories — GNPS/MassIVE, MetaboLights, and the Metabolomics Workbench —
through Pan-ReDU metadata harmonization into a single, queryable knowledge
graph of studies, assays, samples, spectra, features, molecular annotations,
and their provenance. It links annotations to the assay that produced them and
to the papers that describe their study, so that cross-repository questions
can be answered directly in SPARQL.

## Why another metabolomics KG?

Public repositories expose raw data and study metadata for reuse, but the
analytical layer that emerges after a study is processed remains fragmented:
annotation tables have different columns and conventions per repository and
per workflow, and they rarely point to each other, to spectra, or to
publications. MetaboKG addresses this as a reusable Semantic Web resource
with four contributions:

1. **A knowledge graph** integrating GNPS/MassIVE, MetaboLights, and the
   Metabolomics Workbench through Pan-ReDU metadata harmonization.
2. **A semantic model**, published as an OWL ontology, grounded in
   [PROV-O](https://www.w3.org/TR/prov-o/) and
   [DCAT](https://www.w3.org/TR/vocab-dcat-3/), that reuses domain ontologies
   (MS, ChEBI, NCBITaxon, ENVO, NCIT, CHMO, OBI, AFO), attaches annotations to
   the assay that produced them, links studies and GNPS jobs to their papers,
   and uses RDF 1.2 reification to qualify spectrum identity claims with their
   evidence.
3. **A declarative, reproducible construction workflow** in RML executed with
   Morph-KGC, with deterministic URIs, curated alignment of Pan-ReDU metadata,
   and an auditable LLM step that recovers task-to-dataset links from papers.
4. **Reusable SPARQL artifacts**: literature-derived competency questions and
   downstream query examples (PFAS retrieval through ChEBI, culture-versus-
   environment occurrence) that run directly on the published graph.

> **Last KG update:** 8 November 2026.

## Architecture

![MetaboKG architecture](doc/architecture.svg)

## Pipeline

### `main.py` stages

A single entry point, [main.py](main.py), drives six stages:

1. **`fetch`** — [data_retriever/pmid.py](data_retriever/pmid.py)  
   Pull PMIDs citing the GNPS and FBMN papers from the NIH iCite API, fetch
   PubMed metadata, download open-access full text from PMC.
2. **`extract`** — [data_retriever/find_massive_gnps.py](data_retriever/find_massive_gnps.py)  
   Convert papers to Markdown with [docling](https://github.com/DS4SD/docling)
   and extract GNPS task identifiers and MassIVE accessions with regular
   expressions.
3. **`jobs`** — [data_retriever/job_download.py](data_retriever/job_download.py)  
   Download and extract GNPS molecular-networking job archives (classical
   molecular networking and feature-based molecular networking).
4. **`map`** — [mapping/script.py](mapping/script.py)  
   Normalize repository artifacts into CSV tables (column renaming,
   wide-to-long conversion, USI resolution, ChEBI resolution) and materialize
   per-artifact RDF with [morph-kgc](https://github.com/morph-kgc/morph-kgc)
   and RML mappings from [mapping/rml/](mapping/rml/). This covers GNPS jobs,
   MetaboLights assays, Metabolomics Workbench studies, and the Pan-ReDU
   metadata.
5. **`load`** — [mapping/load_to_virtuoso.py](mapping/load_to_virtuoso.py)  
   Start [OpenLink Virtuoso 7](https://virtuoso.openlinksw.com/) via
   `docker compose`; bulk-load `/data` (per-artifact KGs), `/schema` (project
   schema), and `/ontology` (external OWL/TTL files) into named graphs; add
   the sample links of [virtuoso/link_samples.sql](virtuoso/link_samples.sql);
   and generate the RDF 1.2 spectrum-identity reifiers of
   [virtuoso/spectrum_match_cosine.sql](virtuoso/spectrum_match_cosine.sql).
   The load is resumable: rerun the script after an interruption, and use
   `--status` to see its progress. `Ontology/` is not tracked in git — pass
   `--populate-ontology` once to download the external ontologies from their
   canonical URLs.
6. **`cq`** — [mapping/load_and_query_kg.py](mapping/load_and_query_kg.py)  
   Run the competency questions in [mapping/CQ/](mapping/CQ/) — self-contained
   SPARQL files, each with the natural-language question in a leading `#`
   comment block — and write one CSV per query to `mapping/CQ/results/`.

### Additional ingestion steps

Some source-specific preparation steps live outside `main.py` and are run
from the repository root before `map`/`load`:

```bash
# Link GNPS tasks to MassIVE datasets from paper text (needs OPENAI_API_KEY)
uv run python data_retriever/link_massive_gnps_llm.py

# Download the MetaboLights and Metabolomics Workbench studies listed in Pan-ReDU
uv run python -m data_retriever.download_studies --tsv test/data/redu_metadata.tsv

# Normalize GNPS2 Nextflow outputs to the GNPS1 layout read by the mapper
uv run python data_retriever/nf_to_proteosafe.py

# Map GNPS, MetaboLights, Workbench, and Pan-ReDU metadata in one pass
uv run python main.py map --source both

# Compute GNPS-to-MassIVE spectrum matching and materialize spectrum-match triples
uv run python main.py map --source spectrum-matches
uv run python main.py map --source spectrum-match-kg
```

See [data_retriever/README.md](data_retriever/README.md) for the source
download and extraction details.

## Semantic model

The model is designed around the questions untargeted metabolomics studies
repeatedly need to answer: which compounds are known from which taxa and
matrices, which workflow and evidence support an annotation, which protocol
produced a measurement, and which publication describes a study.

- **Provenance backbone.** Every resource is organized by its PROV-O class
  (entity, activity, agent) and role (metadata or data), mirroring the
  laboratory and computational sequence.
- **Domain ontologies.** MS is the primary domain ontology, extended with
  MetaboKG-specific concepts such as `MBS:Feature`; chemical entities use
  ChEBI, organisms NCBITaxon, environments ENVO, sample descriptors NCIT, and
  chromatography CHMO. Annotations also carry ClassyFire and NPClassifier
  classes.
- **N-ary pattern and controlled duplication.** Qualified values are
  intermediate resources typed with a domain ontology term and linked with
  generic SIO predicates. Controlled-set values (instrument model, polarity,
  sample type, library quality) are shared OWL named individuals; open-set
  values are merged by value and type. PROV-O entities and activities are
  never merged.
- **Assay-level annotations.** Annotations are linked to the assay that
  produced them (MetaboLights assignment file, Workbench analysis, GNPS job)
  and through it to raw files and samples, never to the study as a whole.
- **Publications and datasets with DCAT.** Each repository is a
  `dcat:Catalog`, each study or MassIVE dataset a `dcat:Dataset`, and each raw
  file a `dcat:Distribution`. Studies and GNPS jobs link to the papers that
  describe them with `dct:isReferencedBy`.
- **Deterministic URIs.** URIs follow `namespace/concept/{hash}` with a
  `shortuuid` hash of the distinguishing attributes of the entity, or of the
  USI for spectra and raw files. Re-running the workflow yields the same URIs
  without a registry, so sources are mapped independently and merge in the
  triple store.

### Spectra, USIs, and RDF 1.2 identity evidence

GNPS spectra are identified by their
[Universal Spectrum Identifier (USI)](https://www.psidev.info/usi), which also
mints their URI, so the same spectrum receives the same node whichever source
mentions it. This applies only to GNPS/MassIVE: MetaboLights and Workbench
annotation tables do not record which spectrum supports an annotation, so for
these repositories the USI identifies the raw file only.

A GNPS job works on clustered spectra, not on the raw scans of the MassIVE
dataset it analysed. To recover the raw scans, each GNPS spectrum is searched
against the files of its MassIVE dataset with the `CosineGreedy` score of
[matchms](https://github.com/matchms/matchms), keeping pairs with a cosine of
at least 0.9 and at least 6 shared peaks, and asserting the two spectra are
identical with `SIO:001242`. The cosine is evidence for this binary identity
claim, so it is carried on the statement itself: each identity triple is
annotated with an RDF 1.2 reifier carrying the cosine of the hit. The identity
triples are produced by RML, while their 56.7M triple annotations are produced
during the Virtuoso bulk load by
[virtuoso/spectrum_match_cosine.sql](virtuoso/spectrum_match_cosine.sql),
until Morph-KGC supports RML 1.2.

## Released graph

The published graph is available as a DOI-identified RDF dump and through a
public SPARQL endpoint.

| Graph                         | Value          |
|-------------------------------|----------------|
| Triples                       | 1,108,301,815  |
| Nodes                         | 181,762,812    |
| Typed entities                | 100,974,472    |
| Spectrum identity reifiers    | 56.7M          |
| Molecular annotations         | 6.15M          |
| Features                      | 9.64M          |
| Spectra with USI              | 3.09M          |
| MetaboLights studies          | 1,605          |
| Metabolomics Workbench studies| 2,250          |
| MassIVE datasets              | 268            |
| GNPS task–dataset pairs       | 672            |
| Samples (Pan-ReDU)            | 465,380        |
| Papers (DOI) / linked studies | 972 / 1,484    |

| Resource                        | Location                                                     |
|---------------------------------|--------------------------------------------------------------|
| Dataset DOI and RDF dump        | <https://doi.org/10.5281/zenodo.25287023>                    |
| Public SPARQL endpoint          | <https://ns.inria.fr/metaboKG/sparql>                        |
| Code, mappings, documentation   | <https://github.com/HolobiomicsLab/MetaBoKG>                 |
| Schema documentation            | <https://ns.inria.fr/metaboKG>                               |
| Schema and data namespaces      | `https://ns.inria.fr/metaboKG/schema/`, `.../data/`          |

## Knowledge graph layout

| Component                        | Location                                                     | Notes                                                                         |
|----------------------------------|--------------------------------------------------------------|-------------------------------------------------------------------------------|
| Materialised per-artifact KGs    | [mapping/kg/](mapping/kg/)                                   | One gzipped N-Triples file per GNPS job, MetaboLights assay, Workbench study, or ReDU/Pan-ReDU metadata |
| Intermediate tables              | [mapping/csv_output/](mapping/csv_output/)                   | Normalized CSV tables read by the RML mappings; `spectrum_matches.csv` for cosine matching |
| Project schema (classes + props) | [Schema/](Schema/)                                           | Full MetaboKG schema (classes, properties, ReDU hierarchies)                  |
| Imported ontologies              | [Ontology/](Ontology/)                                       | SIO, MS, ENVO, NCBITaxon, Uberon, PROV-O, DCAT, CHMO, AFO, NCIT subset (`ncit_restricted.ttl`) |
| RML mappings                     | [mapping/rml/](mapping/rml/)                                 | Templates per source: GNPS/FBMN/MN, MTBLS, MW, PanRedu, spectrum_match        |
| Competency questions             | [mapping/CQ/](mapping/CQ/)                                   | Self-contained SPARQL (`.rq`) files; results in `mapping/CQ/results/`         |
| Downstream query examples        | [downstream/](downstream/)                                   | PFAS ChEBI-hierarchy query and Tara culture/environment occurrence query      |
| Virtuoso scripts                 | [virtuoso/](virtuoso/)                                       | Sample linking and RDF 1.2 cosine reifier generation                          |

### Schema and prefixes

[Schema/](Schema/) holds the full schema for MetaboKG: class declarations,
property declarations, and the ReDU class hierarchy (`metabokg.ttl`,
`reDU_extraction_collection.ttl`, `reDU_internal_standard.ttl`,
`reDU_organism.ttl`, `reDU_sample_type.ttl`). Two namespaces are used
throughout:

| Prefix | IRI                                      | Role                                |
|--------|------------------------------------------|-------------------------------------|
| `MBS:` | `<https://ns.inria.fr/metaboKG/schema/>` | Schema-level terms (classes, props) |
| `MBD:` | `<https://ns.inria.fr/metaboKG/data/>`   | Instance-level resources (data)     |

Reused vocabularies include PROV-O, DCAT, DCT, RDFS, SIO, AFO, and the OBO
Foundry ontologies CHEBI, NCBITaxon, MS, ENVO, NCIT, CHMO, and OBI. See the
schema documentation at <https://ns.inria.fr/MetaboKG/doc/index-en.html> and
the modeling figures in [doc/](doc/):
[metabokg.png](doc/metabokg.png) (core schema),
[databases_integrated.png](doc/databases_integrated.png) (integrated
repositories), [metadata.png](doc/metadata.png) (metadata model),
[Full_GNPS.png](doc/Full_GNPS.png) (GNPS annotations), and
[LibrarySpec.png](doc/LibrarySpec.png) (library spectra).

## Competency questions

Twelve competency questions derived from the untargeted metabolomics
literature are described in
[mapping/CQ/asb_competency_questions.md](mapping/CQ/asb_competency_questions.md).
The corresponding SPARQL files live in [mapping/CQ/](mapping/CQ/) — each with
the natural-language question in a leading `#` comment block, the shared
prefix set, and the query body. They are run by
[mapping/load_and_query_kg.py](mapping/load_and_query_kg.py) (`main.py cq`),
which writes one CSV per query to `mapping/CQ/results/`.

| ID  | Competency question                                                                                                   | Query |
|-----|-----------------------------------------------------------------------------------------------------------------------|-------|
| 1   | Which adduct forms are reported for a given compound in each ion mode, and how many annotations support each form?    | [CQ01.rq](mapping/CQ/CQ01.rq) |
| 2   | Within one analysis, which compounds are annotated with the same adduct on several features at clearly different retention times? | [CQ04.rq](mapping/CQ/CQ04.rq) |
| 3   | How many annotations exceed the precursor mass tolerance expected for the mass spectrometer that acquired the data (0.01 Da for Orbitrap, 0.02 Da for Q-TOF)? | [CQ05.rq](mapping/CQ/CQ05.rq) |
| 4   | How many annotations rely on library spectra that carry no InChIKey, for each library quality grade?                | [CQ07.rq](mapping/CQ/CQ07.rq) |
| 5   | Which compounds annotated in biological samples are also annotated in the blanks of the same dataset?                | [CQ08.rq](mapping/CQ/CQ08.rq) |
| 6   | Which chemical classes are annotated across the largest number of taxonomic families?                                | [CQ09.rq](mapping/CQ/CQ09.rq) |
| 7   | Which public runs from different datasets share sample type, organism, instrument model and polarity, and could be analysed together? | [CQ19.rq](mapping/CQ/CQ19.rq) |
| 8   | What share of the features of each FBMN analysis has a library match with a cosine of at least 0.7, at least 6 shared peaks and a precursor mass within 0.02 Da? | [CQ22.rq](mapping/CQ/CQ22.rq) |
| 9   | Which articles, datasets and analysis workflows stand behind the annotations of a given compound, and how good is the best library match in each analysis? | [CQ43.rq](mapping/CQ/CQ43.rq) |
| 10  | How were the samples in which a given compound is annotated extracted, separated and measured, and how many samples follow each combination? | [CQ44.rq](mapping/CQ/CQ44.rq) |
| 11  | For each molecular family, which chemical class is supported by most of its members when library matches and predicted classes are combined? | — (needs molecular-network edges and predicted classes) |
| 12  | On which part of a known molecule is the structural change carried by an unidentified analogue most likely located? | — (needs MS/MS peak lists) |

### What the graph can answer

The graph answers cross-repository questions about:

- **Chemical annotation and adducts** — adduct forms per compound and ion
  mode, stereoisomer and isobaric ambiguity, isomer separation across
  retention times, and precursor mass tolerance per instrument.
- **Annotation quality and evidence** — library-quality grades, annotations
  lacking InChIKeys, contaminant compounds shared with dataset blanks, and
  library-match evidence.
- **Taxonomy, chemistry, and environment** — chemical classes across
  taxonomic families, chemical classes in marine versus other biomes, and
  compounds annotated across datasets, organisms, sample types, and body
  sites.
- **Provenance and workflow** — articles, datasets, analyses, and workflows
  behind an annotation together with the best library match.
- **Protocols and sample preparation** — extraction, separation, and
  measurement combinations behind annotated samples, and public runs that
  share sample type, organism, instrument, and polarity.

Spectra are identified by their USI only and are not directly integrated in
the graph, and neither are molecular-network edges.

## Downstream query examples

Two example queries under [downstream/](downstream/) show how the graph is
used in practice:

- [CQ_ChEBI_PFAS.rq](downstream/CQ_ChEBI_PFAS.rq) retrieves PFAS through the
  ChEBI hierarchy across all repositories.
- [CQ_Tara.rq](downstream/CQ_Tara.rq) cross-references compounds annotated in
  cultures with environmental samples, a case that motivated an insightful
  downstream analysis.

We warmly thank the Tara Oceans project for this useful case.

### PFAS across repositories (ChEBI hierarchy)

```sparql
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX owl: <http://www.w3.org/2002/07/owl#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX MS: <http://purl.obolibrary.org/obo/MS_>
PREFIX SIO: <http://semanticscience.org/resource/SIO_>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX AFO: <http://purl.allotrope.org/ontologies/role#AFRL_>
PREFIX OBI: <http://purl.obolibrary.org/obo/OBI_>
PREFIX CHMO: <http://purl.obolibrary.org/obo/CHMO_>
PREFIX CHEBI: <http://purl.obolibrary.org/obo/CHEBI_>
PREFIX NCBITaxon: <http://purl.obolibrary.org/obo/NCBITaxon_>
PREFIX NPC: <https://w3id.org/emi/npc#>
PREFIX dct: <http://purl.org/dc/terms/>
PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX MBS: <https://ns.inria.fr/metaboKG/schema/>

SELECT ?chebiLabel ?chebi ?database ?analysis ?massiveDataset ?paper ?paperTitle
       (COUNT(DISTINCT ?annotation) AS ?nAnnotations)
       (SAMPLE(?usi) AS ?exampleUSI)
WHERE {
  {
    SELECT DISTINCT ?chebi ?annotation WHERE {
      { ?chebi rdfs:subClassOf* CHEBI:134091 } UNION
      { ?chebi rdfs:subClassOf* CHEBI:172406 } UNION
      { ?chebi rdfs:subClassOf* CHEBI:83814 } UNION
      { ?chebi rdfs:subClassOf* CHEBI:63922 }
      ?annotation SIO:000008 ?chebi ;
                  a MBS:MolecularAnnotation .
    }
  }
  OPTIONAL { ?chebi rdfs:label ?chebiLabel }
  {
    FILTER NOT EXISTS { ?anyTask prov:hadMember ?annotation }
    ?annotation prov:wasDerivedFrom ?sample .
    ?rawFile prov:wasDerivedFrom ?sample ; a dcat:Distribution .
    ?study dcat:distribution ?rawFile ; dct:identifier ?analysis .
    ?catalog dcat:dataset ?study ; dct:title ?database .
    OPTIONAL { ?rawFile SIO:000673 ?usi }
    OPTIONAL { ?study dct:isReferencedBy ?paper . OPTIONAL { ?paper dct:title ?paperTitle } }
  } UNION {
    ?task prov:hadMember ?annotation ; dct:identifier ?analysis .
    BIND ("MassIVE / GNPS" AS ?database)
    OPTIONAL { ?task dct:isReferencedBy ?paper . OPTIONAL { ?paper dct:title ?paperTitle } }
    OPTIONAL {
      { ?annotation prov:wasDerivedFrom ?spec . ?spec a MS:1003067 }
      UNION
      { ?annotation prov:wasDerivedFrom ?cl . ?cl a MS:1003265 ; prov:wasDerivedFrom ?spec }
      ?spec SIO:000673 ?usi .
    }
    OPTIONAL { ?annotation prov:wasDerivedFrom ?samp . ?samp a SIO:001050 .
               ?raw prov:wasDerivedFrom ?samp .
               ?ds dcat:distribution ?raw ; dct:identifier ?massiveDataset }
  }
}
GROUP BY ?chebiLabel ?chebi ?database ?analysis ?massiveDataset ?paper ?paperTitle
ORDER BY ?chebiLabel ?database ?analysis
```

### Culture and environmental samples (Tara Oceans)

```sparql
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX dct: <http://purl.org/dc/terms/>
PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX MS: <http://purl.obolibrary.org/obo/MS_>
PREFIX SIO: <http://semanticscience.org/resource/SIO_>
PREFIX MBS: <https://ns.inria.fr/metaboKG/schema/>

SELECT ?sampleType ?taxonLabel ?environmentLabel ?dataset ?repository ?paper ?usi
WHERE {
  ?key a MS:1002894 ; prov:value "WWNNZCOKKKDOPX-UHFFFAOYSA-N" .   # trigonelline
  ?ann a MBS:MolecularAnnotation ; SIO:000008 ?key ; prov:wasDerivedFrom ?sample .
  ?sample a SIO:001050 ; SIO:000008 ?sampleType .
  FILTER REGEX(STR(?sampleType), "sampletype_(culture_|microalgae$|algae$|environmental$)")
  OPTIONAL { ?sample prov:wasDerivedFrom ?source .
    OPTIONAL { ?source a ?taxon . ?taxon rdfs:label ?taxonLabel .
               FILTER REGEX(STR(?taxon), "NCBITaxon_") }
    OPTIONAL { ?source SIO:000068 ?env . ?env rdfs:label ?environmentLabel } }
  OPTIONAL { ?raw prov:wasDerivedFrom ?sample ; a MS:1003083 .
    OPTIONAL { ?raw SIO:000673 ?usi }
    ?study dcat:distribution ?raw ; dct:identifier ?dataset .
    ?catalog dcat:dataset ?study ; dct:title ?repository .
    OPTIONAL { ?study dct:isReferencedBy ?paper } }
}
```

## Getting started

### Prerequisites

- **Docker** (Virtuoso RDF store)
- **Python 3.12+**
- **[uv](https://docs.astral.sh/uv/)** for dependency management
- **`OPENAI_API_KEY`** for the LLM task–dataset link extraction step
- Disk and memory sized for the graph (over one billion triples in the
  released graph; the published load was run on Virtuoso 7.2 with 64 GB RAM)

### Install

```bash
git clone https://github.com/HolobiomicsLab/MetaBoKG.git
cd MetaBoKG
uv sync
```

### Run the pipeline

```bash
# Full pipeline through main.py stages
uv run python main.py all

# Run any subset, in any order; extra arguments after the stage name are
# forwarded to the underlying script
uv run python main.py fetch
uv run python main.py extract --workers 8
uv run python main.py jobs --gnps-version 1 --max-workers 8
uv run python main.py map --source both --shard 0/3
uv run python main.py load --populate-ontology   # first run: fetch external ontologies
uv run python main.py load --reload              # later runs: refresh /data only
uv run python main.py cq
uv run python main.py cq --only CQ01 CQ04 CQ05    # re-run a subset of the CQs

# Chain a subset (extras forwarded to every stage)
uv run python main.py map load cq
```

A full build takes about three hours with three parallel shards. See
[Additional ingestion steps](#additional-ingestion-steps) for the source
download, LLM linking, and spectrum matching commands that are not part of
`main.py`.

`fetch` reads its seed PMIDs from `SOURCE_PMIDS` in
[data_retriever/pmid.py](data_retriever/pmid.py); edit them there to retarget.

## Running Virtuoso by hand

`main.py load` wraps everything below. The raw commands are documented here
in case you want to drive Virtuoso directly.

Volumes mounted by [docker-compose.virtuoso.yml](docker-compose.virtuoso.yml):

| Host                   | Container    | Contents                                                           |
|------------------------|--------------|--------------------------------------------------------------------|
| `mapping/kg/`          | `/data`      | Materialised KGs (gzipped N-Triples, `*.nt.gz`, and legacy `*.ttl`) |
| `mapping/csv_output/`  | `/csv`       | `spectrum_matches.csv` and related tables read by Virtuoso SQL      |
| `Schema/`              | `/schema`    | Project schema (`metabokg.ttl` and ReDU mappings)                   |
| `Ontology/`            | `/ontology`  | External ontologies (`sio.owl`, `envo.owl`, `ncbitaxon.owl`, …)     |

### Start Virtuoso

```bash
docker compose -f docker-compose.virtuoso.yml up -d
```

Wait until the server is ready by checking the logs:

```bash
docker logs -f metabokg-virtuoso
```

SPARQL endpoint at <http://localhost:8890/sparql>.

### Reload only the data graph

`ld_dir` does not deduplicate against previous loads. To rebuild `/data`
after a fresh materialisation while keeping schema/ontology graphs in place:

```bash
uv run python main.py load --reload
```

or by hand:

```bash
docker exec -i metabokg-virtuoso isql 1111 dba dba <<'SQL'
SPARQL CLEAR GRAPH <https://ns.inria.fr/metaboKG/graph/main>;
DELETE FROM DB.DBA.LOAD_LIST WHERE ll_graph = 'https://ns.inria.fr/metaboKG/graph/main';
ld_dir('/data', '*.nt.gz', 'https://ns.inria.fr/metaboKG/graph/main');
ld_dir('/data', '*.ttl', 'https://ns.inria.fr/metaboKG/graph/main');
rdf_loader_run();
checkpoint;
SQL
```

The load script additionally runs
[virtuoso/link_samples.sql](virtuoso/link_samples.sql) and
[virtuoso/spectrum_match_cosine.sql](virtuoso/spectrum_match_cosine.sql) to
link samples and generate the RDF 1.2 cosine reifiers.

To wipe everything and start fresh:
`docker compose -f docker-compose.virtuoso.yml down -v && docker compose -f docker-compose.virtuoso.yml up -d`.

## Future work

- **Simpler mapping of spectrum-match evidence.** Generate the evidence
  attached to spectrum identity claims directly from the mappings as tooling
  matures.
- **On-demand access to spectra.** Retrieve spectra and peak lists when a
  query needs them, instead of storing them in the graph.
- **Agentic skills.** Provide documentation skills that let LLM agents query
  and update the graph while staying grounded in its provenance.

## Contributing

Contributions are welcome — open a pull request or start a discussion if you
want to extend the ontology, the RML mappings, the extractor heuristics, or
add a competency question. Bug reports with a reproducible job ID are
especially appreciated.

## License

- **Code, mappings, and schema:** [Apache License, Version 2.0](https://www.apache.org/licenses/LICENSE-2.0).
- **Knowledge graph data authored by MetaboKG** (provenance and cross-source
  links): CC BY 4.0.
- **Source-derived triples** retain their source license; each dataset carries
  its license with `dct:license` and `dct:accessRights` (MetaboLights per
  study, Metabolomics Workbench CC BY-NC-ND 4.0, MassIVE datasets and GNPS
  jobs CC0 1.0).

## Citing

MetaboKG is described in:

> Féraud, M., Boukhajou, D., Gandon, F., Nothias, L.-F. *Integrated
> Untargeted Metabolomics Open Data in MetaboKG Analysis-centric Knowledge
> Graph.*

Paper: <https://arxiv.org/abs/2605.24706>.  
Resource DOI: <https://doi.org/10.5281/zenodo.25287023>.

## Contact

Matthieu Feraud — [matthieu.feraud@univ-cotedazur.fr](mailto:matthieu.feraud@univ-cotedazur.fr).
