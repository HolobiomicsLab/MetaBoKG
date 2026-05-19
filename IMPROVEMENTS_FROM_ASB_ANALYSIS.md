# MetaboKG — Improvement Proposals from ASB Comparative Analysis

**Status:** Draft proposal for discussion
**Date:** 2026-05-18
**Scope:** Architectural improvements to MetaboKG informed by a comparative analysis with AgenticScienceBuilder (ASB), Yuxing Lu et al.'s MetaKG, the Earth Metabolome Initiative projects (emikg, metrin-kg), and the design work for an LLM-driven metabolomics domain adapter.

---

## 1. Context

This document is the reciprocal of `AgenticScienceBuilder/docs/FRAMEWORK_IMPROVEMENTS.md`. While analyzing how to strengthen ASB's metabolomics adapter, we found that several improvements would benefit MetaboKG itself — and that a tighter integration between MetaboKG, ASB, and Scriptorium is achievable with a modest refactor.

### 1.1 Source materials analyzed

- **MetaboKG (this repo)** — `/Users/nothiasl/git/MetaBoKG/`
  - `Framework/creation.py` — OLS lookup + LLM header annotation
  - `Framework/relation_finder.py` — Spacy + FAISS entity/relation extraction
  - `Framework/solo_agent.py`, `two_agent.py` — agentic query loops
  - `mapping_morph_kgc/script.py` — Morph-KGC orchestration
  - `mapping_morph_kgc/mappingSource.ttl` — RML mappings
  - `Graph/Turtle2/schemaClass.ttl` — RDF class definitions
  - `Ontology/*.owl` — imported vocabularies (PSI-MS, ChEBI, NPClassifier, etc.)
  - `mongoDB.py` — MongoDB persistence layer
- **MetaboKG manuscript** — `/Users/nothiasl/git/MetaboKG_manuscript/`
- **ASB** — `/Users/nothiasl/git/AgenticScienceBuilder/` (especially `src/agentic_science_builder/domain_plugin.py`, `metabolomics_agent.py`)
- **MetaKG** — `/Users/nothiasl/git/MetaKG/` (Yuxing Lu et al.)
- **emikg** — `/Users/nothiasl/git/emikg/` (Earth Metabolome Initiative)
- **metrin-kg** — `/Users/nothiasl/git/metrin-kg/` (Earth Metabolome Initiative)

### 1.2 What MetaboKG already does very well

MetaboKG has several patterns that are **best-in-class** and worth preserving and exporting to other projects:

- **Pan-ReDU 54-column metadata schema** with ontology mapping (top-5 OLS candidates, 80% accuracy on method fields) — the most mature harmonized schema we have seen across public metabolomics repositories
- **OLS4 top-K + LLM selector** for ontology resolution — explicitly preferred over forcing a top-1 answer
- **Workflow-aware class hierarchy** distinguishing GNPS / SIRIUS / Canopus / matchms as subclasses of MS:1001456/MS:1001457, enabling tool-specific filtering in SPARQL
- **Compositional string decomposition** for solvents and method descriptions (e.g., "methanol-water (4:1) + 0.1% formic acid" → structured components with ChEBI URIs)
- **Composite individual aggregation** for organism deduplication — combining taxon + country + environment + sex + lifecycle + age into a single individual (98.4% row reduction)
- **Universal Annotation Identifier (UAI)** extending USI with workflow-specific suffixes for post-hoc cross-analysis linkage
- **PROV-O backbone** for entity → activity → agent provenance chains
- **Named individuals over literal values** — semantic expressivity without graph explosion
- **File-level provenance URIs** anchored to source identifiers

These are the patterns the broader metabolomics KG community should be adopting. Several have been recommended for adoption in the ASB metabolomics adapter (see companion document).

### 1.3 Where MetaboKG can be strengthened

The comparative analysis surfaced the following opportunities. None of them are deficiencies in what MetaboKG does — they are about how it is structured and how it interfaces with adjacent projects.

- Schema is maintained in parallel artifacts (TTL classes, OWL, RML, Python code) without a single source of truth
- Ingestion and serialization are intermingled in `mapping_morph_kgc/script.py`
- No formal status tracking between pipeline steps (restart-after-failure requires manual surgery)
- MongoDB layer is heavy for what is functionally an intermediate cache
- Re-implements paper/repo ingestion that ASB could provide
- Several reusable components (OLS top-K resolver, compositional parser) are embedded in MetaboKG instead of being shared packages
- No RO-Crate output — outputs are isolated Turtle files
- Custom annotation properties where emerging community standards (mzPAF, mzQC) could substitute

---

## 2. Improvement Proposals

### 2.1 Adopt LinkML as the single source of truth for schemas

**Current state:**

MetaboKG maintains four parallel artifacts that must stay coherent:

- `Graph/Turtle2/schemaClass.ttl` — RDF class definitions
- `Ontology/*.owl` — imported and extended vocabularies
- `mapping_morph_kgc/mappingSource.ttl` — RML mappings
- Python code in `Framework/` that must align with all of the above

When the schema evolves (e.g., a new annotation tool is added), each artifact must be updated by hand. Drift is mechanically possible.

**Proposal:**

Define the MetaboKG schema in LinkML YAML. Generate the four artifacts:

- `linkml generate owl` → OWL ontology
- `linkml generate rml` → RML mappings (replaces hand-written `mappingSource.ttl`)
- `linkml generate pydantic` → Python dataclasses for `Framework/`
- `linkml generate jsonschema` → validation for incoming data
- `linkml generate shacl` → SHACL shapes for output validation
- `linkml generate markdown` → docs

**Benefits:**

- Drift becomes mechanically impossible
- New tool/property additions require editing one YAML file
- The `examples:` block lets you commit canonical instances that are validated in CI
- Aligns naturally with NMDC, MIxS, INCLUDE schemas — opens future federation
- Aligns with the proposed `asb-domain-core` package (see §2.6)

**Cost:** One-time migration. LinkML has good documentation and the schema can be developed incrementally.

---

### 2.2 Decouple ingestion from serialization

**Current state:**

`mapping_morph_kgc/script.py` does both: it parses mzML/MGF/CSV inputs **and** generates RDF triples. Tests are hard to write; mocking input formats requires mocking RDF output.

**Proposal:**

Split into two layers:

```
importers/
  mzml.py          # mzML → typed Python objects (Spectrum, Scan, etc.)
  mgf.py           # MGF → typed Python objects
  mwtab.py         # mwTab JSON → typed Python objects
  isa_tab.py       # ISA-Tab → typed Python objects
  gnps_classical.py
  panrendu.py      # Pan-ReDU TSV → typed Python objects

serializers/
  turtle.py        # typed objects → Turtle (via LinkML-generated RML)
  rocrate.py       # typed objects → RO-Crate JSON-LD
  json.py          # typed objects → JSON
```

The typed Python objects are generated from the LinkML schema (§2.1). Importers and serializers exchange these objects through clean, testable interfaces.

**Benefits:**

- Unit tests use fixture JSON instead of mocking RDF
- New input format = new importer file; no impact on serialization
- New output format = new serializer file; no impact on parsers
- Aligns with ASB's `importers/` pattern (and with Yuxing Lu's MetaKG modular extractors)

---

### 2.3 Status-tracked pipeline (PENDING / SUCCESS / FAILED)

**Current state:**

`mapping_morph_kgc/script.py` is implicit-sequential. If the mwTab mapping fails, you must manually figure out what was already produced and what needs to re-run.

**Proposal:**

Adopt the emikg enricher pattern. Each pipeline step is a class with:

```python
class Enricher(ABC):
    name: str
    inputs: list[Path]
    outputs: list[Path]
    state: EnrichmentState  # PENDING | RUNNING | SUCCESS | FAILED

    @abstractmethod
    def can_run(self, context) -> bool: ...

    @abstractmethod
    def run(self, context) -> EnrichmentResult: ...
```

Persist state to a small JSON file on disk between steps. Each step is one `prov:Activity` in the final PROV-O trace.

**Benefits:**

- Restart-after-failure is one line of code, not a manual triage
- Partial KG outputs are valid (just missing the failed step's triples)
- Each step is independently testable
- Aligns with ASB's proposed enricher chain (`asb-domain-core`)

**Source pattern:** `emikg/enrichers/enrichers/enricher.py` — adopt the abstract Enricher class but **not** the PostgreSQL backing store (overkill for MetaboKG's needs; a JSON state file is sufficient).

---

### 2.4 Replace MongoDB with file-based intermediates for benchmark/CI

**Current state:**

`mongoDB.py` provides a persistence layer for parsed mzML/MGF data. This is useful for interactive exploration but heavy for batch processing and CI.

**Proposal:**

- Keep MongoDB as an **optional** backend for interactive exploration (LangGraph / agentic query loops)
- For batch and CI pipelines, persist parsed objects as JSON or Parquet files in a `cache/` directory
- A `--backend mongo|files` flag selects the storage

**Benefits:**

- CI does not require a MongoDB instance
- Reproducibility runs ship a single tarball of intermediates
- Dependency tree is smaller for users who only need the batch pipeline

---

### 2.5 Add RO-Crate as a primary output

**Current state:**

MetaboKG outputs Turtle files (`Graph/Turtle2/`, `mapping_morph_kgc/kg/`). These are valuable but isolated — they lack the contextual metadata that makes them citable, portable, and FAIR-compliant in a single artifact.

**Proposal:**

Wrap MetaboKG outputs in RO-Crate 1.1:

- A `ro-crate-metadata.json` at the root describing the dataset, agents, software versions, license
- Turtle files referenced as `MediaObject` / `Dataset` entries
- PROV-O activities surfaced in the RO-Crate `@graph`
- Optional: SHACL shapes packaged alongside for validation

**Benefits:**

- One-click citable via Zenodo (DOI minting works with RO-Crate)
- ASB, Scriptorium, EMIKG, ENPKG all read RO-Crate natively
- The metabolomics community (MetaboLights, PSI) is adopting RO-Crate progressively

---

### 2.6 Adopt `asb-domain-core` and position MetaboKG as a downstream consumer

**Current state:**

MetaboKG re-implements paper/repository ingestion (PDF parsing not present, but GNPS job ingestion, mwTab ingestion, etc., overlap with what ASB does).

**Proposal:**

A shared package `asb-domain-core` (described in the ASB companion document) will host:

- `DomainPlugin` ABC + Registry
- LinkML schemas for metabolomics
- Importers for community standards (Pan-ReDU, ISA-Tab, mzTab, mwTab)
- Resolvers (OLS4 top-K, ChEBI, NCBI Taxon)
- Pluggable serializers

MetaboKG can adopt this package and reposition itself:

- **Input:** RO-Crate from ASB (containing extracted metadata + skill bundle + paper-anchored claims)
- **Output:** KG with MetaboKG's deep contributions — workflow-aware class hierarchy, composite organism individuals, UAI annotations, named-individual strategy

The result: MetaboKG focuses on what it does best (the **analytical KG layer**) and stops duplicating ingestion logic.

**Benefits:**

- MetaboKG codebase shrinks (the ingestion-heavy `Framework/` modules can be retired or refactored to import from `asb-domain-core`)
- Cross-project consistency: an OBI term resolved in ASB matches what MetaboKG produces, by construction
- Manuscript narrative strengthens: "MetaboKG sits on top of a standards-based extraction layer (ASB) and contributes the analytical KG layer"

---

### 2.7 Extract reusable components and contribute them upstream

**Current state:**

Two MetaboKG components are excellent and could benefit the broader ecosystem if extracted:

- `Framework/creation.py` — OLS4 top-K candidate filtering with LLM selector. Currently embedded; intermingled with MetaboKG-specific glue.
- The compositional parser for solvents and method strings — currently inline.

**Proposal:**

- Extract into two small packages, e.g., `panrendu-resolver` and `chemistry-compositional-parser`
- Publish on PyPI (or as Git submodules within `asb-domain-core`)
- MetaboKG continues using them; ASB adopts them; Scriptorium audit modules can use them

**Benefits:**

- The lab's IP is visible and citable as standalone artifacts
- Bug fixes and improvements benefit all three projects simultaneously
- Empirical evidence (the 80% top-5 accuracy claim in the manuscript) becomes verifiable on external benchmarks

---

### 2.8 Adopt emerging community standards: mzPAF, mzQC

**Current state:**

MetaboKG defines custom annotation properties for spectral matches and quality observations.

**Proposal:**

- **mzPAF** (Peak Annotation Format, HUPO-PSI draft) — adopt for spectral annotation strings. This standard is gaining momentum and adoption reduces long-term divergence cost.
- **mzQC** (Quality Control) — adopt as a complement to MSI identification levels for run-level and feature-level quality metrics.

These do not replace MetaboKG's contributions; they replace custom vocabulary in areas where the community has converged.

---

### 2.9 Schema-driven testing with example instances

**Current state:**

Testing schema correctness requires reading the TTL and verifying examples by hand.

**Proposal:**

LinkML supports `examples:` blocks in the schema. Each class can ship with positive and negative examples that are validated in CI:

```yaml
classes:
  Spectrum:
    examples:
      - description: A typical MS2 spectrum with precursor and peaks
        value:
          id: mzspec:MTBLS123:file_42:scan:1024
          precursor_mz: 245.05
          ms_level: 2
          peaks: [...]
```

**Benefits:**

- Regressions on schema changes are caught immediately
- New contributors have working examples to copy
- The schema doc generator (LinkML markdown) inlines these for reference

---

### 2.10 Replace hand-maintained docs with generated docs

**Current state:**

`Doc/` contains primarily reference PDFs (e.g., mzTab specification). The MetaboKG-internal documentation lives in the manuscript and a `README.md`.

**Proposal:**

- `linkml generate markdown` produces class-by-class reference docs
- Host these as a static site (mkdocs or similar) under `/docs/api/`
- Free authors to focus the manuscript and `README.md` on motivation, design rationale, and tutorials (SPARQL queries, competency questions) rather than schema reference

---

## 3. Convergence Architecture

If the proposals above are adopted, the three projects align as follows:

```
                    ┌───────────────────────────────────────┐
                    │       asb-domain-core (LinkML)        │
                    │  schemas + resolvers + importers      │
                    │  + panrendu-resolver (ex-MetaboKG)    │
                    │  + compositional-parser (ex-MetaboKG) │
                    └────────────┬──────────────────────────┘
                                 │
              ┌──────────────────┼──────────────────┐
              │                  │                  │
        ┌─────▼─────┐      ┌─────▼─────┐      ┌─────▼─────┐
        │    ASB    │      │ MetaboKG  │      │Scriptorium│
        │ (extract) │      │ (KG build)│      │  (write)  │
        │           │──RO──┤           │──KG──┤           │
        │           │ Crate│           │      │           │
        └───────────┘      └───────────┘      └───────────┘
```

**Roles:**
- **ASB** extracts structured information from papers + repos, producing RO-Crate capsules with Pan-ReDU-aligned metadata, skill bundles, and PROV-O provenance.
- **MetaboKG** consumes ASB capsules, applies its analytical KG transformations (workflow-aware hierarchy, composite individuals, UAI), and produces a queryable RDF graph.
- **Scriptorium** consumes both — ASB capsules for claim/evidence anchoring, MetaboKG graphs for KG-grounded literature review — and produces publication-grade manuscripts.

**Shared contracts:**
- LinkML schemas in `asb-domain-core`
- RO-Crate as the inter-project handoff format
- USI / UAI as identifier conventions
- PROV-O for provenance

---

## 4. Suggested Phasing for MetaboKG

### Phase 1 — Foundation (minimal disruption, ~2–3 weeks)
- §2.1 Define LinkML schema for one entity type (e.g., `Spectrum` + `Scan`); generate Pydantic + OWL; verify outputs match current Turtle. Proof of concept.
- §2.5 Add RO-Crate wrapper around current Turtle output. No code refactor; just a top-level manifest.
- §2.9 Add 5–10 example instances to schema; wire into CI.

### Phase 2 — Decoupling (~4–6 weeks)
- §2.1 Complete LinkML migration; retire hand-maintained TTL/OWL/RML.
- §2.2 Split `mapping_morph_kgc/script.py` into `importers/` + `serializers/`.
- §2.3 Wrap pipeline steps in `Enricher` classes with state tracking.
- §2.4 File-based intermediates as default; MongoDB as opt-in.

### Phase 3 — Convergence (~6–10 weeks, contingent on `asb-domain-core` being available)
- §2.6 Adopt `asb-domain-core` as a dependency; accept ASB RO-Crate as input.
- §2.7 Extract `panrendu-resolver` and `chemistry-compositional-parser` into shared packages.
- §2.8 Migrate annotation properties to mzPAF; add mzQC for quality.
- §2.10 Generated docs deployed as a site.

---

## 5. References and Pointers

### Key MetaboKG files

- `Framework/creation.py` — OLS lookup + LLM header annotation (candidate for extraction §2.7)
- `Framework/relation_finder.py` — Spacy + FAISS entity extraction
- `Framework/solo_agent.py`, `two_agent.py` — agentic query loops (keep, but separate from extraction)
- `mapping_morph_kgc/script.py` — orchestration (candidate for split §2.2)
- `mapping_morph_kgc/mappingSource.ttl` — RML mappings (candidate for LinkML generation §2.1)
- `Graph/Turtle2/schemaClass.ttl` — RDF class definitions (candidate for LinkML migration §2.1)
- `Ontology/*.owl` — imported vocabularies (kept; referenced from LinkML mappings)
- `mongoDB.py` — persistence layer (candidate for optional-ization §2.4)

### Companion document

- `AgenticScienceBuilder/docs/FRAMEWORK_IMPROVEMENTS.md` — framework-wide improvements for ASB, including the `asb-domain-core` package specification.

### External standards referenced

- LinkML: https://linkml.io
- RO-Crate 1.1: https://www.researchobject.org/ro-crate/
- HUPO-PSI controlled vocabularies: https://www.psidev.info/groups/controlled-vocabularies
- mzPAF (Peak Annotation Format): HUPO-PSI draft
- mzQC: https://github.com/HUPO-PSI/mzQC
- USI (Universal Spectrum Identifier): https://www.psidev.info/usi
- mzTab-M 2.0: https://www.psidev.info/mztab

### Related projects in the analysis

- **MetaKG** (Yuxing Lu et al.): `/Users/nothiasl/git/MetaKG/` — modular extractor pattern adopted (one file per source); KGE pipeline not adopted (out of scope for an extraction/KG-build framework)
- **emikg**: `/Users/nothiasl/git/emikg/` — enricher pattern with task status adopted
- **metrin-kg**: `/Users/nothiasl/git/metrin-kg/` — config-driven step-by-step orchestration confirmed as good practice

---

## 6. Open Questions

1. LinkML migration strategy — incremental (entity by entity) or big-bang? Incremental is safer but extends Phase 1.
2. Is the lab interested in extracting reusable components (`panrendu-resolver`, `chemistry-compositional-parser`) as standalone packages, or keep them embedded?
3. Does adopting `asb-domain-core` change the manuscript's positioning of MetaboKG? Potentially helpful narrative: "MetaboKG as the analytical KG layer on top of standards-based extraction."
4. mzPAF is still a draft. Adopt now (and contribute back) or wait for stabilization?
5. SHACL validation policy — strict (reject non-conforming inputs) or warn-only?
6. What is the maintenance burden trade-off between MongoDB (interactive querying) and file-based intermediates (CI, reproducibility)?
