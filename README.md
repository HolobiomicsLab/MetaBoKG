# MetaBoKG

**An analysis-centric knowledge graph framework for untargeted metabolomics.**

MetaBoKG turns the heterogeneous outputs of public mass-spectrometry repositories
— spectra, features, GNPS molecular-network jobs, library annotations,
confidence evidence, sample metadata, environmental and taxonomic context —
into a single, queryable knowledge graph. It is designed to keep the link
between every annotation and the analytical artifact, sample, and study it
came from explicit, so that biochemical questions can be asked across
hundreds of analyses at once instead of one job at a time.

## Why another metabolomics KG?

Public infrastructures (GNPS/MassIVE, MetaboLights, Metabolomics Workbench,
Pan-ReDU) have made raw data and study metadata broadly reusable, and recent
graphs such as ENPKG and METRIN-KG have shown the value of semantic
integration for compound-centric reasoning. The analytical layer, however,
stays fragmented: spectra, features, workflow outputs, annotations,
confidence evidence, and sample context live in different tables, with
different IDs, and rarely point to each other. MetaBoKG addresses that
fragmentation with three contributions:

1. **A transformation workflow** that preserves links between repository
   exports, analytical files, spectra, features, and annotation results —
   from raw download all the way to SPARQL.
2. **A semantic model** grounded in [PROV-O](https://www.w3.org/TR/prov-o/)
   and [SIO](https://semanticscience.org/), aligned with the
   [Mass Spectrometry ontology (MS)](https://www.ebi.ac.uk/ols4/ontologies/ms),
   [ChEBI](https://www.ebi.ac.uk/chebi/), [NCBITaxon](https://www.ncbi.nlm.nih.gov/taxonomy),
   [ENVO](https://sites.google.com/view/environmentontology/home), and
   [NCIT](https://ncithesaurus.nci.nih.gov/) — so provenance, analytical
   evidence, metadata attributes, and controlled-vocabulary terms all live
   in the same graph.
3. **A Universal Annotation Identifier (UAI)** strategy that extends the
   [Universal Spectrum Identifier (USI)](https://www.psidev.info/usi) with
   workflow-specific components, enabling late binding, incremental
   ingestion, and post-hoc linkage across analyses.

The current release scales to **680 GNPS molecular-networking jobs** and is
evaluated through a battery of competency questions on biochemical
enrichment, environmental specificity, and cross-instrument analytical
variation.

## Architecture

```text
       ┌────────────────────────────────────────────────────────────┐
       │  Public sources                                            │
       │   PubMed / iCite ── PMC ── GNPS/MassIVE ── ReDU ── MTBLS    │
       └────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
  ┌───────────────────────────────────────────────────────────────────┐
  │  Pipeline (main.py)                                               │
  │                                                                   │
  │   fetch ─► extract ─► jobs ─► map ─► load ─► cq                   │
  │   PMIDs   GNPS/MassIVE   GNPS    morph-kgc   Virtuoso   SPARQL    │
  │   PDFs    Zenodo IDs    archives  + RML       graphs    + CQ CSVs │
  └───────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
       ┌────────────────────────────────────────────────────────────┐
       │  Knowledge graph                                           │
       │   PROV-O · SIO · MS · ChEBI · NCBITaxon · ENVO · NCIT      │
       │   anchored on Universal Annotation Identifiers (UAI)       │
       └────────────────────────────────────────────────────────────┘
```

## Pipeline

A single entry point, [main.py](main.py), drives six stages:

1. **`fetch`** — [data_retriever/pmid.py](data_retriever/pmid.py)  
   Pull PMIDs citing a seed paper from the NIH iCite API, fetch PubMed
   metadata, download open-access PDFs from the PMC AWS S3 mirror.
2. **`extract`** — [data_retriever/find_massive_gnps.py](data_retriever/find_massive_gnps.py)  
   Convert PDFs to markdown with [docling](https://github.com/DS4SD/docling);
   regex-mine GNPS task IDs (with OCR-tolerant fuzzy matching), MassIVE
   accessions, and Zenodo records.
3. **`jobs`** — [data_retriever/job_download.py](data_retriever/job_download.py)  
   Download and extract the GNPS job archives (classical molecular
   networking and feature-based molecular networking) referenced in every
   paper.
4. **`map`** — [mapping/script.py](mapping/script.py)  
   Materialise per-job RDF with [morph-kgc](https://github.com/morph-kgc/morph-kgc)
   and RML mappings from [mapping/rml/](mapping/rml/); write Turtle to
   `mapping/kg/`. Pan-ReDU metadata, MetaboLights MAF tables, and
   Metabolomics Workbench mwTab files share the same RML scaffolding.
5. **`load`** — [mapping/load_to_virtuoso.py](mapping/load_to_virtuoso.py)  
   Start [OpenLink Virtuoso 7](https://virtuoso.openlinksw.com/) via
   `docker compose`; bulk-load `/data` (per-job KGs), `/schema` (project
   schema), and `/ontology` (external OWL files) into named graphs.
6. **`cq`** — [mapping/load_and_query_kg.py](mapping/load_and_query_kg.py)  
   Run the competency-question SPARQL suite against the live endpoint and
   write results to [CQ/](CQ/).

## Getting started

### Prerequisites

- **Docker** (Virtuoso RDF store)
- **Python 3.10+**
- **[uv](https://docs.astral.sh/uv/)** for dependency management

### Install

```bash
git clone https://github.com/yourusername/MetaBoKG.git
cd MetaBoKG
uv sync
```

### Run the full pipeline

```bash
uv run python main.py all
```

Or run any subset, in any order. Extra arguments after the stage name are
forwarded to the underlying script:

```bash
uv run python main.py fetch
uv run python main.py extract --workers 8
uv run python main.py jobs --gnps-version 1 --max-workers 8
uv run python main.py map
uv run python main.py load --reload
uv run python main.py cq --only CQ1 CQ3 CQ27

# chain a subset (extras forwarded to every stage)
uv run python main.py map load cq
```

`fetch` reads its seed PMID from `SOURCE_PMID` in
[data_retriever/pmid.py](data_retriever/pmid.py); edit it there to retarget.

## The Universal Annotation Identifier (UAI)

Every annotation, sample, feature, and scan minted by MetaBoKG is anchored
on a `MBclass:UAI` node carrying a strict, machine-checkable subset of
properties (`MBprop:collectionID`, `mzml`, `annotation`, `hit`,
`featureTable`, `feature`, `scan`). This gives three properties for free:

- **Late binding** — an annotation row can be ingested before its sample
  metadata is available, and re-linked when ReDU lands.
- **Incremental ingestion** — re-running a GNPS job overwrites only its own
  named slice of the graph (`main.py load --reload`).
- **Post-hoc linkage** — two annotations on the same sample, same feature,
  or same compound across two different studies become a single SPARQL
  join (see CQ1, CQ4, CQ32 in [CQ/](CQ/)).

## Knowledge graph layout

| Component                        | Location                       | Notes                                                       |
|----------------------------------|--------------------------------|-------------------------------------------------------------|
| Per-job materialised TTLs        | [mapping/kg/](mapping/kg/)     | One TTL per GNPS / MTBLS / MW / ReDU artifact               |
| Project schema (classes + props) | [Graph/Schema/](Graph/Schema/) | `class.ttl`, `property.ttl`, ReDU class hierarchy           |
| Imported ontologies              | [Ontology/](Ontology/)         | SIO, MS, ChEBI, NCBITaxon, ENVO, NCIT, NPC, ClassyFire, …   |
| RML mappings                     | [mapping/rml/](mapping/rml/)   | One template per source (GNPS, FBMN, MN, ReDU, MTBLS, MW)   |
| Competency questions             | [CQ/](CQ/)                     | 35+ SPARQL queries in `load_and_query_kg.py`, CSV results   |

## Competency questions

The evaluation suite in
[mapping/load_and_query_kg.py](mapping/load_and_query_kg.py) covers three
axes called out in the paper:

- **Biochemical enrichment** — compound recurrence across studies (CQ3),
  shared chemical signatures between studies (CQ4), reverse-metabolomics
  footprints across sample types, biofluids, and microbial cultures
  (CQ32–CQ35).
- **Environmental and taxonomic specificity** — organism × compound matrices
  (CQ6), extraction-method × chemical-class associations (CQ7), health-status
  × compound (CQ34).
- **Cross-instrument analytical variation** — retention-time drift across
  instruments (CQ12) and chromatographies (CQ13), precursor m/z
  reproducibility (CQ17), adduct × polarity consistency (CQ20), library
  quality × MQScore (CQ24).

Plus structural sanity checks on the UAI graph itself (CQ9, CQ29, CQ30).

## Running Virtuoso by hand

`main.py load` wraps everything below. The raw commands are documented here
in case you want to drive Virtuoso directly.

Volumes mounted by [docker-compose.virtuoso.yml](docker-compose.virtuoso.yml):

| Host                | Container    | Contents                                                           |
|---------------------|--------------|--------------------------------------------------------------------|
| `mapping/kg/`       | `/data`      | morph-kgc materialised TTLs (one per GNPS / MTBLS / MW / ReDU job) |
| `Graph/Schema/`     | `/schema`    | Project schema (`class.ttl`, `property.ttl`, ReDU mappings, …)     |
| `Ontology/`         | `/ontology`  | External ontologies (`sio.owl`, `envo.owl`, `ncbitaxon.owl`, …)    |

### Start Virtuoso

```bash
docker compose -f docker-compose.virtuoso.yml up -d
```

SPARQL endpoint at <http://localhost:8890/sparql>, ISQL on port 1111. State
persists in the `virtuoso-db` named volume.

### Full bulk load

```bash
docker exec -i metabokg-virtuoso isql 1111 dba dba <<'SQL'
ld_dir('/data',     '*.ttl', 'https://ns.inria.fr/metaboKG/graph/main');
ld_dir('/schema',   '*.ttl', 'https://ns.inria.fr/metaboKG/graph/schema');
ld_dir('/ontology', '*.ttl', 'https://ns.inria.fr/metaboKG/graph/ontology');
ld_dir('/ontology', '*.owl', 'https://ns.inria.fr/metaboKG/graph/ontology');
rdf_loader_run();
checkpoint;
SELECT ll_state, count(*) FROM DB.DBA.LOAD_LIST GROUP BY ll_state;
SQL
```

Notes:

- `.obo` files (e.g. `Ontology/classyfire.obo`) are not RDF and must be
  converted to Turtle/OWL first.
- `rdf_loader_run()` blocks until all queued files complete — for the full
  GNPS set expect several minutes. Don't Ctrl-C; to watch progress, open a
  second ISQL session and re-run the `SELECT ll_state, count(*) …` query.
- States in `DB.DBA.LOAD_LIST`: `0` queued, `1` in progress, `2` loaded. To
  reset rows stuck at `1` after an aborted run:
  `UPDATE DB.DBA.LOAD_LIST SET ll_state = 0, ll_started = NULL WHERE ll_state = 1;`.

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
ld_dir('/data', '*.ttl', 'https://ns.inria.fr/metaboKG/graph/main');
rdf_loader_run();
checkpoint;
SQL
```

To wipe everything and start fresh:
`docker compose -f docker-compose.virtuoso.yml down -v && docker compose -f docker-compose.virtuoso.yml up -d`.

### Editing mounts on an existing volume

Virtuoso generates `virtuoso.ini` from env vars **only on first boot** and
reads it from the persistent `/database` volume on every subsequent start.
If you add a new mount after the volume already exists, `DirsAllowed` won't
pick it up. Patch the ini in place:

```bash
docker exec metabokg-virtuoso sh -c \
  "sed -i 's|^DirsAllowed.*|DirsAllowed = ., /opt/virtuoso-opensource/share/virtuoso/vad, /data, /schema, /ontology|' /database/virtuoso.ini"
docker restart metabokg-virtuoso
```

## Roadmap

- Freeze the metabolomic-ontology IRI policy and publish a versioned release.
- Land full RML coverage for **MetaboLights** (MAF / MzTab) and
  **Metabolomics Workbench** (mwTab) so they participate in the same UAI
  graph as GNPS jobs.
- Expand the competency-question battery with reverse-metabolomics queries
  inspired by Gentry *et al.* (Nature, 2024) and the Charron-Lamoureux *et
  al.* protocol (Nat. Protoc., 2025).
- Publish a public SPARQL endpoint and a snapshot dump.

## Contributing

Contributions are welcome — open a pull request or start a discussion if you
want to extend the ontology, the RML mappings, the extractor heuristics, or
add a competency question. Bug reports with a reproducible job ID are
especially appreciated.

## License

Licensed under the [Apache License, Version 2.0](https://www.apache.org/licenses/LICENSE-2.0).

## Contact

Matthieu Feraud — [matthieuferaud31@gmail.com](mailto:matthieu.feraud@univ-cotedazur.fr).
