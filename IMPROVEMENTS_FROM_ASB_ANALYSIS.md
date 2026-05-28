# MetaBoKG — Improvement Proposals from ASB Comparative Analysis

**Status:** Draft proposal for discussion
**Date:** 2026-05-19 (refresh of 2026-05-18 draft)
**Scope:** Architectural improvements to MetaBoKG informed by a comparative
analysis with AgenticScienceBuilder (ASB), Yuxing Lu et al.'s MetaKG, the
Earth Metabolome Initiative projects (emikg, metrin-kg), and the design work
for an LLM-driven metabolomics domain adapter.

> **Refresh note (2026-05-19).** The original draft referenced an older
> incarnation of this repository (`Framework/`, `mongoDB.py`,
> `mapping_morph_kgc/script.py`, monolithic `mappingSource.ttl`, agentic
> query loops). Several of those concerns have already been resolved or
> obsoleted by the move to the current six-stage `main.py` pipeline. This
> revision realigns every proposal with the code that actually exists on
> `main` today.

---

## 1. Context

This document is the reciprocal of `AgenticScienceBuilder/docs/FRAMEWORK_IMPROVEMENTS.md`.
While analyzing how to strengthen ASB's metabolomics adapter, we found that
several improvements would benefit MetaBoKG itself — and that a tighter
integration between MetaBoKG, ASB, and Scriptorium is achievable with a
modest refactor.

### 1.1 Source materials analyzed

- **MetaBoKG (this repo)** — `/home/matthieu/Documents/ICN/MetaBoKG/`
  - [main.py](main.py) — six-stage CLI: `fetch` → `extract` → `jobs` → `map` → `load` → `cq`
  - [data_retriever/pmid.py](data_retriever/pmid.py) — iCite + PubMed + PMC PDF fetch
  - [data_retriever/find_massive_gnps.py](data_retriever/find_massive_gnps.py) — docling PDF → markdown + regex/fuzzy GNPS/MassIVE/Zenodo extraction
  - [data_retriever/hex_finder.py](data_retriever/hex_finder.py) — four-stage GNPS hex-ID detectors
  - [data_retriever/link_massive_gnps_llm.py](data_retriever/link_massive_gnps_llm.py) — LiteLLM (gpt-4.1-mini) linker, paragraph-context driven
  - [data_retriever/job_download.py](data_retriever/job_download.py) — GNPS/MassIVE/MetaboLights/MetabolomicsWorkbench archive download
  - [mapping/script.py](mapping/script.py) — morph-kgc orchestration over multiple RML templates
  - [mapping/rml/](mapping/rml/) — 15 hand-written RML templates: `GNPS.ttl`, `FBMN_GNPS.ttl`, `MN_GPNS.ttl`, `FULL_GNPS.ttl` (concatenated at runtime), `PanRedu.ttl`, `MTBLS.ttl`, `MW.ttl`, `maf.ttl`, `SIRIUS.ttl`, `sirius_*.ttl`, `mzTab1.ttl`, `mzTab2.ttl`
  - [mapping/load_to_virtuoso.py](mapping/load_to_virtuoso.py) — `docker compose` + `ld_dir` + `rdf_loader_run()`
  - [mapping/load_and_query_kg.py](mapping/load_and_query_kg.py) — competency-question runner against the live SPARQL endpoint
  - [mapping/deduplicate.py](mapping/deduplicate.py) — SPARQL-based UAI dedup helpers
  - [Schema/](Schema/) — `class.ttl`, `property.ttl`, `metadata.ttl`, plus the ReDU class hierarchy (`reDU_organism.ttl` ≈ 100k lines, `reDU_extraction_collection.ttl`, `reDU_internal_standard.ttl`, `reDU_sample_type.ttl`)
  - [Graph/](Graph/) — drawio diagrams + concept-anchored TTLs (`Scan.ttl`, `Spectrum.ttl`, `Source.ttl`, `Feature.ttl`, `Annotation.ttl`, `Results.ttl`, `Run.ttl`)
  - [Ontology/](Ontology/) — `metabokg.ttl` (the MetaBoKG OWL) + imported vocabularies (MS, ChEBI, NCBITaxon, ENVO, NCIT, SIO, NPC, ClassyFire, …)
  - [utils/findTerminOnto.py](utils/findTerminOnto.py) — OLS4 top-K resolver with concentration/mixture preprocessing
  - [utils/udf.py](utils/udf.py) — morph-kgc UDFs (`safe_uri`, `shortuuid_uri`, `pan_mapping`, …)
  - [utils/reDU_mapping/](utils/reDU_mapping/) — Pan-ReDU column-wise term mapping pipeline
  - [CQ/](CQ/) — 35 competency-question CSV outputs
- **MetaBoKG manuscript** — `paper/MetaboKG_ An Analysis-centric Knowledge Graph Framework for Untargeted Metabolomics.md`
- **ASB** — `/Users/nothiasl/git/AgenticScienceBuilder/` (`src/agentic_science_builder/domain_plugin.py`, `metabolomics_agent.py`)
- **MetaKG** — `/Users/nothiasl/git/MetaKG/` (Yuxing Lu et al.)
- **emikg** — `/Users/nothiasl/git/emikg/` (Earth Metabolome Initiative)
- **metrin-kg** — `/Users/nothiasl/git/metrin-kg/` (Earth Metabolome Initiative)

### 1.2 What MetaBoKG already does very well

MetaBoKG has several patterns that are **best-in-class** and worth preserving
and exporting to other projects:

- **End-to-end six-stage pipeline** (`main.py`) — paper discovery (PMID +
  PMC), accession mining (docling + four-stage hex finder), GNPS/MTBLS/MW
  archive download, RML materialization, Virtuoso bulk load, competency
  query — driven by a single CLI with chainable stages.
- **LLM-anchored GNPS ↔ MassIVE linkage** ([link_massive_gnps_llm.py](data_retriever/link_massive_gnps_llm.py))
  using paragraph-level context from the converted PDFs and JSON-mode
  responses for verifiable mappings — `job_massive_llm.csv` becomes the
  canonical join key consumed by `mapping/script.py`.
- **Workflow-aware class hierarchy** distinguishing FBMN / MN / SIRIUS /
  Canopus / library matching as specialisations under MS:1001456 / MS:1001457,
  enabling tool-specific filtering in SPARQL ([mapping/competency_questions.md](mapping/competency_questions.md)).
- **Compositional string decomposition** for solvents and method strings
  (e.g. `"methanol-water (4:1) + 0.1% formic acid"`) — implemented in the
  PanRedu RML (`mapping/rml/PanRedu.ttl::Map_Protocol`) together with
  `findTerminOnto.py` preprocessing.
- **Composite individual aggregation** for organism deduplication —
  taxon + country + biome + environmental material + sex + life stage + age
  collapse into one `SIO:Source` individual ([mapping/script.py](mapping/script.py)
  `pan_redu_to_dfs`).
- **Universal Annotation Identifier (UAI)** extending USI with
  workflow-specific suffixes (`collectionID`, `mzml`, `annotation`, `hit`,
  `featureTable`, `feature`, `scan`) — see [README.md](README.md#the-universal-annotation-identifier-uai).
- **PROV-O backbone** for entity → activity → agent provenance chains, with
  every annotation, feature, scan, and software call cast as a `prov:Activity`.
- **Named individuals over literal values** — semantic expressivity
  without graph explosion; `Schema/class.ttl` materialises Blank/QC/Sample,
  CSI:FingerID/Canopus scores, library quality grades as named instances.
- **OLS4 top-K resolver with mixture-aware preprocessing**
  ([utils/findTerminOnto.py](utils/findTerminOnto.py)) — handles concentration
  suffixes `(1:1)`, comma-separated mixtures, multi-ontology constraints.
- **Reproducible Virtuoso bulk load** ([mapping/load_to_virtuoso.py](mapping/load_to_virtuoso.py))
  with `--reload` semantics that clear only the data graph, preserving
  schema and ontology graphs (130M triples, 1,374 collections, 402k UAIs,
  218k annotations, 196k samples per the current live endpoint).

These are the patterns the broader metabolomics KG community should be
adopting. Several have been recommended for adoption in the ASB metabolomics
adapter (see companion document).

### 1.3 Where MetaBoKG can be strengthened

The comparative analysis surfaced the following opportunities. None of them
are deficiencies in what MetaBoKG does — they are about how it is structured
and how it interfaces with adjacent projects.

- The schema lives in **four parallel artifacts** that must stay coherent —
  `Ontology/metabokg.ttl` (OWL), `Schema/{class,property,metadata}.ttl`
  (used classes/properties), `mapping/rml/*.ttl` (15 RML templates), and the
  Python column expectations in `mapping/script.py` + `utils/udf.py`.
- The **FULL_GNPS.ttl trick** — `mapping/script.py::_write_full_gnps_mapping`
  concatenates `GNPS.ttl` + (`MN_GPNS.ttl` or `FBMN_GNPS.ttl`) at runtime
  and writes the result back to disk before invoking morph-kgc. This is a
  workaround for the absence of a true mapping-composition layer.
- The **UAI URI template mismatch** is still open
  ([mapping/MAPPING_CHECKLIST.md](mapping/MAPPING_CHECKLIST.md) §UAI consistency):
  PanRedu keys `<URI_UAI>` on `{USI}`, GNPS keys `<#GNPS_UAI_URI>` on
  `{task_id}_{id}` — same conceptual UAI, different IRIs.
- **No formal status tracking** between pipeline stages — `main.py` skips
  on `kg_path.exists()` and stages fail fast; there is no persisted
  PENDING/SUCCESS/FAILED record per (stage, file).
- **Stage and serialization are still intermingled** inside
  `mapping/script.py` (`gnps_to_dfs`, `pan_redu_to_dfs`, etc., return DataFrames
  but the same module writes the runtime RML template and triggers
  serialization).
- The **agentic query layer** that used to live in `Framework/` has been
  removed; the testing/exploration code in `test/` would benefit from being
  reframed as either a thin LangGraph client over the SPARQL endpoint, or
  retired in favor of the competency-question runner.
- **No RO-Crate output** — outputs are 326 isolated Turtle files in
  `mapping/kg/` plus the competency-query CSVs.
- **Custom annotation properties** where emerging community standards
  (mzPAF, mzQC) could substitute.
- **Reusable assets are embedded** — `utils/findTerminOnto.py`,
  `data_retriever/hex_finder.py`, the docling-driven extractor, and the
  GNPS↔MassIVE LLM linker are general-purpose enough to live as small
  packages that ASB and Scriptorium could depend on.

---

## 2. Improvement Proposals

### 2.1 Adopt LinkML as the single source of truth for schemas

**Current state:**

MetaBoKG maintains four parallel artifacts that must stay coherent:

- `Ontology/metabokg.ttl` — OWL ontology of MetaBoKG classes and properties
- `Schema/{class,property,metadata}.ttl` plus `Schema/reDU_*.ttl` — named
  individuals and the ReDU class hierarchy
- `mapping/rml/*.ttl` — **15** hand-written RML templates, plus a 16th
  (`FULL_GNPS.ttl`) regenerated at runtime by concatenation
- Python in `mapping/script.py` (column expectations, repo routing) and
  `utils/udf.py` (URI minting functions) that must align with all of the above

When the schema evolves (e.g. a new SIRIUS column or a new annotation tool),
each artifact must be updated by hand. The open UAI template mismatch in
`MAPPING_CHECKLIST.md` is a concrete example of the drift this enables.

**Proposal:**

Define the MetaBoKG schema in LinkML YAML. Generate the four artifacts:

- `gen-owl` → OWL ontology (replaces hand-maintained `Ontology/metabokg.ttl`)
- `gen-rml` → the RML templates (replaces `mapping/rml/*.ttl` and obsoletes
  the `FULL_GNPS.ttl` concatenation hack — composition becomes a YAML
  `imports:` declaration)
- `gen-pydantic` → typed dataclasses consumed by `mapping/script.py`'s
  `*_to_dfs` functions and by future Python-side validators
- `gen-jsonschema` → validation for incoming TSV/CSV/JSON (mwTab, MAF, GNPS
  exports)
- `gen-shacl` → SHACL shapes for output validation against the materialised
  graphs in `mapping/kg/`
- `gen-doc` (markdown) → reference docs

**Benefits:**

- Drift becomes mechanically impossible across the four artifacts.
- The runtime RML concatenation in `_write_full_gnps_mapping` disappears
  — composition is declarative.
- New tool / property additions = one YAML edit.
- The `examples:` block lets us commit canonical instances that are
  validated in CI (see §2.9).
- Aligns naturally with NMDC, MIxS, INCLUDE schemas — opens future
  federation.
- Aligns with the proposed `asb-domain-core` package (see §2.6).

**Cost:** One-time migration. LinkML has good documentation and the schema
can be developed incrementally entity-by-entity (start with `UAI`, `Spectrum`,
`Scan`, `Feature` — they touch every RML file).

**Open issue this would close:** the UAI URI-template mismatch
([mapping/MAPPING_CHECKLIST.md](mapping/MAPPING_CHECKLIST.md#uai-consistency-cross-file))
becomes one shared `UAI` slot in the YAML.

---

### 2.1.1 Decision (2026-05-28): use CSVW for column context, not LinkML

**We will not adopt LinkML for §2.1.** Reasons:

1. **No CSV input-validation need.** LinkML's cheapest, highest-confidence win
   here is JSON-Schema/SHACL validation of `mapping/tmp/*.csv` — exactly what
   [mapping/linkml_schema.py](mapping/linkml_schema.py) already does. But those
   CSVs are produced by our own `*_to_dfs` functions in
   [mapping/script.py](mapping/script.py); they are internal intermediates, not
   third-party input. Validating data we just generated buys little and costs
   the ~90 hand-maintained column definitions in `linkml_schema.py`.
2. **LinkML cannot express the output (graph) shape.** The value of the RML is
   the *graph* shape: every measurement column is reified into a typed node
   (`parent mass` → an `MS:1002234` node carrying `prov:value`) and URIs are
   minted by FNML functions ([mapping/rml/FULL_GNPS.ttl](mapping/rml/FULL_GNPS.ttl)).
   LinkML core ships no `gen-rml` and has no way to declare either pattern;
   reproducing `FULL_GNPS.ttl` would mean authoring a second semantic schema
   *and* a custom generator. The cost outweighs the drift it removes.
3. **What we actually want is per-column *context*, not a class model.** The
   recurring question is "what does column X mean, what datatype is it, and
   which ontology term / RDF property does it become?" — a column-annotation
   problem.

**Instead: CSVW (CSV on the Web, W3C Rec)** — but for *column normalization +
validation only*, **not** RDF generation (Option A, see the scoping decision
below). A CSVW metadata descriptor annotates each column *in place* with
`titles`, `name`, `datatype`, `required`, and `dc:description`. The
`titles`→`name` rename is a declarative, standard way to map every variant's
column headers onto one canonical vocabulary, and the `datatype` / `required`
fields give us free input validation (a real QC win for metabolomics tables).

#### Scoping decision (2026-05-28): CSVW normalizes, RML+FnO maps to RDF

We considered also using CSVW's `aboutUrl` / `propertyUrl` / `valueUrl` to drive
RDF generation (the W3C *Generating RDF from Tabular Data* algorithm), and even
to replace `FULL_GNPS.ttl` outright. **We rejected that** because our mappings
need two things plain CSVW cannot express:

1. **FnO functions.** `func:shortuuid_uri`, `func:pan_mapping`,
   `func:uri_individual` run logic on a cell value (deterministic UUID minting,
   value→ontology-term lookup for `IonMode` / `software`). CSVW URI templates
   (RFC 6570) interpolate raw cell values only — there is no function hook.
2. **Cross-table joins.** The graph stitches subjects from one table to objects
   from another (`SIO:000008` / `SIO:000011`, `prov:hasPrimarySource`). CSVW's
   `foreignKey` only *checks* referential integrity; it does not *generate*
   join-based triples the way RML's `rr:parentTriplesMap` + `rr:joinCondition`
   do.

So **RML+FnO remains the single source of truth for the column→triple mapping**
([FULL_GNPS.ttl](mapping/rml/FULL_GNPS.ttl)), and CSVW sits in front of it as a
header-normalization + validation layer. Keeping the RDF shape in only one place
also avoids the duplication that a parallel CSVW `propertyUrl` block would
create.

**Pipeline:**

```
variant CSV ──CSVW (titles→canonical name + validate)──▶ canonical CSV ──┐
other table ──CSVW (titles→canonical name + validate)──▶ canonical CSV ──┤
                                                                          ├──▶ ONE RML+FnO ──▶ RDF
                                                                          ┘   (joins + functions)
```

Once every variant is canonical, a single per-method RML mapping handles the
joins and FnO and never sees the column-title drift; it references the canonical
`name`s emitted by the normalizer.

**Implementation:** [mapping/csvw_schema.py](mapping/csvw_schema.py) emits the
CSVW descriptor (`--out`), materializes a **canonical CSV** for a variant
(`--normalize`, headers renamed `titles`→`name`), and validates datatypes /
required columns (`--validate`). Reading and datatype handling are delegated to
the W3C-conformant [`csvw`](https://github.com/cldf/csvw) library (cldf/csvw)
rather than a hand-rolled CSV reader, so the descriptor is checked against the
CSVW spec — that is also what flagged our first draft's invalid interleaving of
virtual and real columns. It is seeded with the FBMN cluster-summary, `sources`,
and GNPS annotation tables (the ones [FULL_GNPS.ttl](mapping/rml/FULL_GNPS.ttl)
maps); other tables follow the same column-annotation pattern.

> **On the other CSVW tools surveyed.** RDF::Tabular (Ruby, the reference
> translator) and Swirrl `csv2rdf` (Java) are both strong CSVW→RDF engines, but
> RDF generation is exactly the part we keep in RML, so a heavy CSVW→RDF
> translator earns its keep only if you drop RML. CoW (`cow_csvw`, Python) pins
> an ancient `pyyaml` that no longer builds on Python 3.13. The pure-Python
> cldf/csvw library does the normalization + validation we actually need with no
> extra runtime.

---

### 2.2 Split ingestion, transformation, and serialization in `mapping/script.py`

**Current state:**

[mapping/script.py](mapping/script.py) packs five concerns into one module:

1. **Discovery** — `iterate_local_sources` globs `data_retriever/gnps_jobs/`,
   `mtbls_study/`, `mw_study/`.
2. **Routing** — `router()` dispatches on `Metadata.repo`.
3. **Parsing/transformation** — `gnps_to_dfs`, `pan_redu_to_dfs`,
   `maf_to_dfs`, `mw_to_dfs` produce DataFrames with repo-specific cleanup
   (regex extraction of polarity, sample-column melting, FBMN/MN branching,
   `clusterinfo` vs. `clusterinfosummary` selection, …).
4. **Mapping assembly** — `_write_full_gnps_mapping` concatenates RML
   fragments and writes them to disk so morph-kgc can pick them up.
5. **Materialization + serialization** — `mapping_create_and_run` runs
   morph-kgc and writes Turtle.

This makes unit testing hard (you mock filesystem state and Turtle output at
once) and couples format-specific code to mapping-engine specifics.

**Proposal:**

Split into three layers — same shape as ASB's `importers/` pattern and
Yuxing Lu's MetaKG modular extractors.

```
importers/        # repo-format → typed DataFrames or Pydantic models
  gnps_fbmn.py    # extracted from gnps_to_dfs (FBMN branch)
  gnps_mn.py      # extracted from gnps_to_dfs (MN branch)
  panredu.py      # extracted from pan_redu_to_dfs
  maf.py          # extracted from maf_to_dfs
  mwtab.py        # extracted from mw_to_dfs
  sirius.py       # new — currently absent from script.py despite mapping/rml/SIRIUS.ttl existing

transform/        # pure DataFrame → DataFrame steps (UDF-equivalent in Python)
  uai.py          # UAI minting (currently spread across utils/udf.py + RML)
  composite_organism.py
  solvent_decomposer.py

serializers/
  morph_kgc.py    # the current mapping_create_and_run wrapper
  rocrate.py      # new — see §2.5
```

The typed objects flow through; morph-kgc remains the workhorse for the
Turtle serializer, but it is no longer the only allowed sink.

**Benefits:**

- Unit tests use fixture CSV/TSV/JSON instead of mocking RDF output.
- Adding a new input format (e.g. SIRIUS — already declared in
  `mapping/rml/SIRIUS.ttl` but never wired in `mapping/script.py::router`)
  is one importer file.
- Adding a new output format (RO-Crate, JSON-LD) is one serializer file.
- Aligns with ASB's `importers/` pattern.

---

### 2.3 Status-tracked pipeline (PENDING / SUCCESS / FAILED)

**Current state:**

[main.py](main.py) chains six stages but treats them as opaque
subprocesses (`stage_fetch`, `stage_extract`, `stage_jobs`, …). Per-file
progress within a stage is implicit:

- `process_file` (in `mapping/script.py`) skips if `kg_path.exists()` and not
  `rewrite=True` — a degraded form of caching that loses any record of
  *why* a file was last processed (or failed).
- `data_retriever/job_download.py` and `data_retriever/find_massive_gnps.py`
  have their own ad-hoc state in `papers_summary.csv`, `merge.csv`,
  `job_massive_llm.csv`, etc.

If `map` fails halfway through 680 GNPS jobs, restart-after-failure means
manually inspecting which `.ttl` files exist in `mapping/kg/`.

**Proposal:**

Adopt the emikg enricher pattern. Each (stage, target) pair becomes a typed
unit:

```python
class Enricher(ABC):
    name: str
    inputs: list[Path]
    outputs: list[Path]
    state: EnrichmentState  # PENDING | RUNNING | SUCCESS | FAILED
    error: str | None

    @abstractmethod
    def can_run(self, context) -> bool: ...

    @abstractmethod
    def run(self, context) -> EnrichmentResult: ...
```

Persist state to a small JSON file (e.g. `mapping/.pipeline_state.json`)
between stages. Each step becomes one `prov:Activity` in the final PROV-O
trace.

**Benefits:**

- Restart-after-failure is one CLI flag, not a manual triage.
- Partial KG outputs are valid (just missing the failed step's triples).
- Each step is independently testable and replayable.
- `main.py` chains can short-circuit unchanged inputs without the file-exists
  hack.
- Aligns with ASB's proposed enricher chain (`asb-domain-core`).

**Source pattern:** `emikg/enrichers/enrichers/enricher.py` — adopt the
abstract Enricher class but **not** the PostgreSQL backing store (overkill
for MetaBoKG's needs; a JSON state file co-located with `mapping/kg/` is
sufficient).

---

### 2.4 Make stage-to-stage intermediates explicit (and trim `data_retriever/` artifacts)

**Current state:**

The Mongo persistence layer that the original draft proposed to retire has
already been removed — there is no `mongoDB.py` on `main` anymore.
What remains, however, is a **profusion of stage outputs in
`data_retriever/`** that play the role of cache/intermediates but are
neither versioned nor documented as such:

- `data_retriever/papers/`, `papers_md/`, `papers_summary.csv`,
  `papers_summary_FBMN.csv`, `merge.csv`, `merge_clean.csv`, `download_summary.csv`
- `data_retriever/job_massive_llm.csv` (consumed by `mapping/script.py`)
- `data_retriever/gnps_jobs/`, `mtbls_study/`, `mw_study/`
- `data_retriever/missing.csv`, `gnps_unique_values.csv`
- `csv_to_sort/*.csv` — orphaned exploratory outputs (matched_terms,
  alternating_ionization, sparql5/6/9, …)

**Proposal:**

- Define a single `cache/` (or `intermediates/`) directory with a documented
  schema for each stage's outputs.
- The Enricher pattern (§2.3) declares `inputs:` and `outputs:` for every
  unit — those file paths become the cache contract.
- Audit `csv_to_sort/` and either delete (orphaned exploratory work) or
  promote to documented intermediates.
- Optional: persist parsed mzML/MGF in Parquet (not JSON) for batch CI runs
  — Parquet is what `pyteomics`-derived DataFrames serialise to cheapest.

**Benefits:**

- CI tarballs are small and reproducible.
- The "what does each CSV in `data_retriever/` mean?" question gets a
  single answer.
- A `make clean` becomes safe; today it is not.

---

### 2.5 Add RO-Crate as a primary output

**Current state:**

MetaBoKG outputs 326 isolated TTL files under [mapping/kg/](mapping/kg/),
plus competency-query CSVs under [CQ/](CQ/). These are valuable but
disconnected — they lack the contextual metadata that makes a release
citable, portable, and FAIR-compliant in a single artifact.

**Proposal:**

Wrap each MetaBoKG release in RO-Crate 1.1:

- A top-level `ro-crate-metadata.json` describing the dataset, agents
  (creator ORCID is already in `Ontology/metabokg.ttl`), software versions
  (uv.lock pins them), license (Apache 2.0).
- Per-job TTL files referenced as `MediaObject` / `Dataset` entries, anchored
  on the GNPS task ID and the MassIVE collection ID(s) from
  `job_massive_llm.csv`.
- PROV-O activities (one per `Enricher` from §2.3) surfaced in the
  RO-Crate `@graph`.
- SHACL shapes (generated from LinkML §2.1) packaged alongside for
  downstream validation.
- Competency-query results from `CQ/` shipped as `Dataset` entries so the
  paper's evaluation is itself archived.

**Benefits:**

- One-click citable via Zenodo (DOI minting works with RO-Crate).
- ASB, Scriptorium, EMIKG, ENPKG all read RO-Crate natively.
- The metabolomics community (MetaboLights, PSI) is adopting RO-Crate
  progressively.

---

### 2.6 Adopt `asb-domain-core` and reposition MetaBoKG as a downstream consumer

**Current state:**

MetaBoKG re-implements paper- and repo-side ingestion that ASB also
provides:

- PDF parsing / accession mining in [data_retriever/](data_retriever/)
  (docling, regex, fuzzy, LLM linker)
- GNPS / MassIVE / MetaboLights / Metabolomics Workbench archive download

These are battle-tested but duplicate work that ASB does (and vice versa).

**Proposal:**

A shared package `asb-domain-core` (described in the ASB companion
document) will host:

- `DomainPlugin` ABC + Registry
- LinkML schemas for metabolomics (per §2.1)
- Importers for community standards (Pan-ReDU, ISA-Tab, mzTab-M 2.0,
  mzTab 1.0, MAF, mwTab)
- Resolvers (the OLS4 top-K resolver from §2.7, ChEBI / NCBI Taxon)
- Pluggable serializers (Turtle via morph-kgc, RO-Crate, JSON-LD)

MetaBoKG can adopt this package and reposition itself:

- **Input:** RO-Crate from ASB (containing extracted metadata + skill
  bundle + paper-anchored claims).
- **Output:** KG with MetaBoKG's deep contributions — workflow-aware class
  hierarchy, composite organism individuals, UAI annotations, named-individual
  strategy, the `Schema/reDU_organism.ttl` 100k-line hierarchy.

The result: MetaBoKG focuses on what it does best (the **analytical KG
layer**) and stops duplicating ingestion logic.

**Benefits:**

- MetaBoKG codebase shrinks: `data_retriever/{find_massive_gnps, link_massive_gnps_llm, job_download}.py` move upstream.
- Cross-project consistency: an OBI term resolved in ASB matches what
  MetaBoKG produces, by construction.
- Manuscript narrative strengthens: "MetaBoKG sits on top of a
  standards-based extraction layer (ASB) and contributes the analytical KG
  layer."

---

### 2.7 Extract reusable components and contribute them upstream

**Current state:**

Several MetaBoKG components are excellent and could benefit the broader
ecosystem if extracted:

- [utils/findTerminOnto.py](utils/findTerminOnto.py) — OLS4 top-K resolver
  with concentration/ratio stripping and comma-mixture decomposition.
  Currently a script, not a package.
- [data_retriever/hex_finder.py](data_retriever/hex_finder.py) +
  [data_retriever/find_massive_gnps.py](data_retriever/find_massive_gnps.py) —
  four-stage GNPS task-ID detector (regex_strict / regex_task_id /
  regex_domain_near / fuzzy_domain) on top of docling-converted markdown.
- [data_retriever/link_massive_gnps_llm.py](data_retriever/link_massive_gnps_llm.py) —
  paragraph-context LLM linker (LiteLLM, JSON mode). The pattern
  *"extract candidate IDs by regex, ground them in paper paragraphs, ask
  the LLM to link"* is reusable across PRIDE↔proteomic-paper, GEO↔transcriptomic-paper,
  etc.
- The compositional parser for solvents and method strings — currently
  spread across `utils/findTerminOnto.py` (concentration regex),
  `utils/reDU_mapping/` (column-level transformations), and
  `mapping/rml/PanRedu.ttl::Map_Protocol` (RML emission).

**Proposal:**

- Extract into small packages, e.g. `ols-topk-resolver`, `gnps-id-finder`,
  `paper-accession-linker`, `chemistry-compositional-parser`.
- Publish on PyPI (or as Git submodules within `asb-domain-core`).
- MetaBoKG continues using them; ASB adopts them; Scriptorium audit
  modules can use them.

**Benefits:**

- The lab's IP is visible and citable as standalone artifacts.
- Bug fixes and improvements benefit all three projects simultaneously.
- Empirical evidence (the OLS top-5 accuracy claim in the manuscript, the
  precision/recall of the four-stage hex finder) becomes verifiable on
  external benchmarks.

---

### 2.8 Adopt emerging community standards: mzPAF, mzQC

**Current state:**

MetaBoKG defines custom annotation properties for spectral matches and
quality observations (mostly anchored on MS / SIO / NCIT terms via
`Schema/property.ttl`).

**Proposal:**

- **mzPAF** (Peak Annotation Format, HUPO-PSI draft) — adopt for spectral
  annotation strings (`mapping/rml/FBMN_GNPS.ttl` consensus-spectrum
  fragment annotation, `mapping/rml/MN_GPNS.ttl` MSn cluster). The
  standard is gaining momentum and adoption reduces long-term divergence
  cost.
- **mzQC** (Quality Control) — adopt as a complement to MSI identification
  levels for run-level and feature-level quality metrics. The
  `LibrarySpecrumQuality` class already in `Schema/class.ttl` is a natural
  anchor.

These do not replace MetaBoKG's contributions; they replace custom
vocabulary in areas where the community has converged.

---

### 2.9 Schema-driven testing with example instances

**Current state:**

Testing schema correctness today means:

- Running `main.py map load cq` and inspecting [CQ/](CQ/) CSVs by eye.
- Running [mapping/deduplicate.py](mapping/deduplicate.py) SPARQL probes by
  hand.
- The [test/](test/) directory holds exploratory experiments
  (`isatab_turtle/`, `mgf_analysis.py`, `read_mwtab.py`,
  `query_metabokg.py`), not a pytest suite.

**Proposal:**

LinkML supports `examples:` blocks in the schema. Each class ships with
positive and negative examples that are validated in CI:

```yaml
classes:
  UAI:
    examples:
      - description: A FBMN annotation UAI
        value:
          collectionID: MSV000087728
          mzml: sample_42.mzML
          feature_table: featuretable.csv
          feature: 1024
          annotation: gnps_lib_v1
          hit: 1
      - description: A PanReDU sample-level UAI
        value:
          collectionID: MSV000087728
          mzml: sample_42.mzML
```

The two examples above also lock down the open UAI template mismatch
(§2.1) at test time.

**Benefits:**

- Regressions on schema changes are caught immediately.
- New contributors have working examples to copy.
- `gen-doc` inlines these for reference docs (§2.10).
- The existing competency-question battery in `CQ/` becomes a second tier
  of CI evaluation (LinkML examples = unit; CQs = integration).

---

### 2.10 Replace hand-maintained docs with generated docs

**Current state:**

[doc/](doc/) ships a WebVOWL view of the ontology (`doc/index-en.html`,
`doc/webvowl/`), the ontology in multiple serializations
(`doc/ontology.{ttl,owl,jsonld,nt}`), and the drawio
`doc/MetaboKG.drawio.svg`. The MetaBoKG-internal documentation lives in
[README.md](README.md) and the manuscript under [paper/](paper/).

The remaining gap: there is no class-by-class reference of the MetaBoKG
namespace itself — readers have to grep [Schema/class.ttl](Schema/class.ttl)
or [Ontology/metabokg.ttl](Ontology/metabokg.ttl).

**Proposal:**

- `gen-doc` (LinkML markdown generator) produces class-by-class reference
  docs from the YAML in §2.1.
- Host these as a static site (mkdocs) under `doc/api/`, alongside the
  existing WebVOWL view.
- Free authors to focus the manuscript and `README.md` on motivation,
  design rationale, and tutorials (SPARQL queries, competency questions)
  rather than schema reference.

---

## 3. Convergence Architecture

If the proposals above are adopted, the three projects align as follows:

```
                    ┌───────────────────────────────────────┐
                    │       asb-domain-core (LinkML)        │
                    │  schemas + resolvers + importers      │
                    │  + ols-topk-resolver  (ex-MetaBoKG)   │
                    │  + gnps-id-finder     (ex-MetaBoKG)   │
                    │  + paper-accession-linker (ex-MetaBoKG)│
                    │  + chemistry-compositional-parser     │
                    └────────────┬──────────────────────────┘
                                 │
              ┌──────────────────┼──────────────────┐
              │                  │                  │
        ┌─────▼─────┐      ┌─────▼─────┐      ┌─────▼─────┐
        │    ASB    │      │ MetaBoKG  │      │Scriptorium│
        │ (extract) │      │ (KG build)│      │  (write)  │
        │           │──RO──┤           │──KG──┤           │
        │           │ Crate│           │      │           │
        └───────────┘      └───────────┘      └───────────┘
```

**Roles:**

- **ASB** extracts structured information from papers + repos, producing
  RO-Crate capsules with Pan-ReDU-aligned metadata, skill bundles, and
  PROV-O provenance.
- **MetaBoKG** consumes ASB capsules, applies its analytical KG
  transformations (workflow-aware hierarchy, composite individuals, UAI,
  ReDU class hierarchy), and produces a queryable RDF graph loaded into
  Virtuoso.
- **Scriptorium** consumes both — ASB capsules for claim/evidence anchoring,
  MetaBoKG graphs for KG-grounded literature review — and produces
  publication-grade manuscripts.

**Shared contracts:**

- LinkML schemas in `asb-domain-core`
- RO-Crate as the inter-project handoff format
- USI / UAI as identifier conventions
- PROV-O for provenance

---

## 4. Suggested Phasing for MetaBoKG

### Phase 1 — Foundation (minimal disruption, ~2–3 weeks)

- §2.1 Define LinkML schema for one entity (`UAI`); generate Pydantic + OWL;
  verify outputs match the current Turtle under `mapping/kg/`. Closing the
  UAI URI-template mismatch is the smallest, highest-value PoC.
- §2.5 Add an RO-Crate wrapper around the current `mapping/kg/` output. No
  code refactor; just a top-level manifest assembled from
  `job_massive_llm.csv` + `papers_summary.csv` + `uv.lock`.
- §2.9 Add 5–10 example instances to the LinkML schema; wire into CI.

### Phase 2 — Decoupling (~4–6 weeks)

- §2.1 Complete LinkML migration; retire hand-maintained TTL/OWL/RML; the
  runtime concatenation in `_write_full_gnps_mapping` disappears.
- §2.2 Split `mapping/script.py` into `importers/` + `transform/` +
  `serializers/`. Wire SIRIUS importer (`mapping/rml/SIRIUS.ttl` already
  exists but `router()` doesn't dispatch to it).
- §2.3 Wrap pipeline steps in `Enricher` classes with persistent state
  (`mapping/.pipeline_state.json`).
- §2.4 Codify the `data_retriever/` cache contract; audit `csv_to_sort/`.

### Phase 3 — Convergence (~6–10 weeks, contingent on `asb-domain-core`)

- §2.6 Adopt `asb-domain-core` as a dependency; accept ASB RO-Crate as input.
- §2.7 Extract `ols-topk-resolver`, `gnps-id-finder`,
  `paper-accession-linker`, `chemistry-compositional-parser` into shared
  packages.
- §2.8 Migrate annotation properties to mzPAF; add mzQC for quality.
- §2.10 Generated docs deployed as a site under `doc/api/`.

---

## 5. References and Pointers

### Key MetaBoKG files

- [main.py](main.py) — six-stage pipeline orchestration (target of §2.3)
- [mapping/script.py](mapping/script.py) — morph-kgc orchestration with
  intermingled parsing + RML assembly + serialization (target of §2.2)
- [mapping/rml/](mapping/rml/) — 15 hand-written RML templates plus
  runtime-concatenated `FULL_GNPS.ttl` (target of §2.1)
- [mapping/load_to_virtuoso.py](mapping/load_to_virtuoso.py) — Virtuoso
  bulk-load orchestration (kept; reused as-is by §2.3 enrichers)
- [mapping/load_and_query_kg.py](mapping/load_and_query_kg.py) — CQ runner
  (kept; second-tier CI under §2.9)
- [mapping/MAPPING_CHECKLIST.md](mapping/MAPPING_CHECKLIST.md) — open RML
  gaps including the UAI URI-template mismatch (closed by §2.1)
- [Schema/](Schema/) — used-class hierarchy and ReDU enumerations (target
  of §2.1 LinkML migration)
- [Ontology/metabokg.ttl](Ontology/metabokg.ttl) — MetaBoKG OWL (target of
  §2.1 generation)
- [data_retriever/find_massive_gnps.py](data_retriever/find_massive_gnps.py),
  [data_retriever/hex_finder.py](data_retriever/hex_finder.py),
  [data_retriever/link_massive_gnps_llm.py](data_retriever/link_massive_gnps_llm.py)
  — candidates for extraction §2.7 / contribution to `asb-domain-core` §2.6
- [utils/findTerminOnto.py](utils/findTerminOnto.py) — OLS4 top-K resolver
  (candidate for extraction §2.7)
- [utils/udf.py](utils/udf.py) — morph-kgc UDFs (consumed by the
  LinkML-generated RML in §2.1)
- [utils/reDU_mapping/](utils/reDU_mapping/) — column-wise ReDU mapping
  pipeline (folds into §2.2 importers/transform layer)

### Companion document

- `AgenticScienceBuilder/docs/FRAMEWORK_IMPROVEMENTS.md` — framework-wide
  improvements for ASB, including the `asb-domain-core` package
  specification.

### External standards referenced

- LinkML: https://linkml.io
- RO-Crate 1.1: https://www.researchobject.org/ro-crate/
- HUPO-PSI controlled vocabularies: https://www.psidev.info/groups/controlled-vocabularies
- mzPAF (Peak Annotation Format): HUPO-PSI draft
- mzQC: https://github.com/HUPO-PSI/mzQC
- USI (Universal Spectrum Identifier): https://www.psidev.info/usi
- mzTab-M 2.0: https://www.psidev.info/mztab

### Related projects in the analysis

- **MetaKG** (Yuxing Lu et al.): modular extractor pattern adopted (one
  file per source); KGE pipeline not adopted (out of scope for an
  extraction/KG-build framework).
- **emikg**: enricher pattern with task status adopted (§2.3).
- **metrin-kg**: config-driven step-by-step orchestration confirmed as good
  practice — `main.py`'s stage chaining is a lighter-weight realisation.

---

## 6. Open Questions

1. LinkML migration strategy — incremental (entity by entity, starting
   with `UAI`) or big-bang? Incremental is safer but extends Phase 1.
2. Is the lab interested in extracting reusable components
   (`ols-topk-resolver`, `gnps-id-finder`, `paper-accession-linker`,
   `chemistry-compositional-parser`) as standalone packages, or keep them
   embedded?
3. Does adopting `asb-domain-core` change the manuscript's positioning of
   MetaBoKG? Potentially helpful narrative: "MetaBoKG as the analytical KG
   layer on top of standards-based extraction."
4. mzPAF is still a draft. Adopt now (and contribute back) or wait for
   stabilization?
5. SHACL validation policy on the generated graphs — strict (reject
   non-conforming inputs) or warn-only?
6. The `csv_to_sort/` directory and `test/` exploratory scripts — promote
   to documented intermediates / tests, or prune?
7. `mapping/rml/SIRIUS.ttl` and the four `sirius_*.ttl` companions exist
   but `mapping/script.py::router` doesn't dispatch to them. Is SIRIUS
   ingestion still in scope, and if so, does it land before or after the
   §2.2 split?
