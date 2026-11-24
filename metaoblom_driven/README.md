# What drives the annotated metabolome in MetaboKG?

**Question.** An experiment is a snapshot of an organism's metabolome. Among
datasets with a similar experimental design and protocol, which metadata best
explain which compounds are annotated in a sample?

**Short answer.** It depends on where the annotations come from.

- **MetaboLights / Workbench** (annotations deposited by the authors): the
  annotated metabolome is driven mainly by who measured it and with which
  annotation library (the platform provider, recorded only in the papers).
  Instrument and extraction method look important before the fill but are
  mostly proxies for the provider. Biology (body part, then organism) becomes
  the main driver only once the platform is held fixed.
- **MassIVE / GNPS** (annotations from spectral matching against the same
  GNPS libraries): the study effect is half as strong, the provider has
  almost no effect, and organism and body part are the leading fields.
- In both, sex, age, health status and disease explain little within a
  study. Annotations are used as presence/absence, so effects on
  concentrations are not visible here.

All commands run from the repo root with `.venv/bin/python`.

---

## 1. Method

### 1.1 Selecting studies from metadata and papers

The full sample x compound matrix of the KG is too large to extract, so the
studies are chosen first and compounds are queried only for them.

1. `meta.py` reads the derived Pan-ReDU table
   (`mapping/csv_output/REDU/redu_metadata/pan_redu.csv`, 465,380 samples,
   3,743 studies) and recomputes the KG sample IRI of each row from its USI
   (same `shortuuid` rule as the RML mapping) -> `meta.parquet`.
2. `dp.rq` lists the studies linked to a paper in the KG
   (`dct:isReferencedBy`) -> `dp.tsv`. 945 of them are in Pan-ReDU.
3. **MetaboLights / Workbench**: human or mouse studies with a known body
   part and a known chromatography (`studies.csv`); 238 have a converted
   full-text paper in `data_retriever/MM_papers_md` (`study_paper.csv`).
4. **MassIVE / GNPS** (`sel_massive.py`): all 133 MassIVE studies of Pan-ReDU
   have a paper. The 87 with at least one sample of 10 or more compounds are
   all kept: 30 human or mouse, 24 bacterial cultures, 10 plants, 7
   environmental, 4 fungal cultures, 4 food, 3 other animals, 2 beverages, 2
   built environment, 1 reference material -> `msv_selected.csv`
   (`msv_selected_first50.csv` is the first pass of 50). Papers come from
   `data_retriever/papers_md` (`msv_paper.csv`).

### 1.2 Querying the compounds

`sel.py` and `sel_massive.py` draw at most 15 biological samples (no QC,
blank or standards) per study x body part x chromatography x polarity
(`sub.parquet`) and ask the KG for their annotated InChIKeys through
`annotation prov:wasDerivedFrom sample` (`pairs.parquet`; under a minute).

- The analysis keeps samples with at least 10 compounds: 7,791 samples in
  280 studies (193 MetaboLights / Workbench, 87 MassIVE).
- A compound is the first block of the InChIKey (stereoisomers merged), used
  as present or absent in a sample.
- `sub_run1.parquet` and `pairs_run1.parquet` are the selection of the first
  run (before the MassIVE studies were added).

### 1.3 Variance explained by each field (`an.py`, `rerun_filled.py`)

- Distance between two samples: Jaccard distance between their compound sets.
- **Across all samples**: for one metadata field, the samples where the field
  is known are grouped by its value. The share of variance explained is the
  PERMANOVA-style adjusted R2: 1 - (within-group mean square / total mean
  square), computed on squared distances.
- **Within a study**: computed only on studies where the field takes more
  than one value. It is the share of the variance left after grouping by
  study that is explained when samples are grouped by study and field value
  together: (R2[study x field] - R2[study]) / (1 - R2[study]).

### 1.4 Overlap between studies (`pairs_an.py`, `rerun_filled.py`)

Sample-level R2 flatters fields with many values, because they partly
identify the study itself. The study-pair comparison avoids this.

- Each study x organism x body part x chromatography x polarity group gets
  one compound set: the compounds present in at least half of its samples
  (groups with at least 10 compounds).
- For every pair of groups from **different** studies, the Jaccard overlap is
  compared between pairs that share a field value and pairs that do not.
- A linear model of the overlap on all "same value" indicators (plus the
  difference in compound-set size) gives each field's effect with the others
  held fixed, and its unique contribution to R2.
- Studies whose compound sets overlap by at least 0.5 are linked, and the
  connected groups are the "similar datasets" (`clusters.csv`, first run).

### 1.5 Checking the papers

Agents read the full text of the papers and extracted the protocol
(`papers_*.csv` -> `extract_*.csv`):

- A: the largest similarity cluster (18 papers).
- B: the other clusters (25 papers).
- C: a control set of 18 human plasma/serum C18 studies that look identical
  in Pan-ReDU but share few compounds.

**Why the platform provider was extracted.** It was not planned. Before the
fill, instrument and extraction method were the fields most associated with
shared compounds, which is implausible as a direct cause. The papers of
cluster A, read with an open question (what do these studies share?), showed
that all were run by Metabolon; cluster B was one lab with a fixed compound
list. "Who measured and annotated" was therefore added to the fill so the
rerun could test it. It stands for the annotation library and fixed pipeline
that come with a provider.

### 1.6 Filling the missing metadata from the papers

- Originals kept as `mapping/csv_output/REDU/redu_metadata/pan_redu.original.csv`
  and `test/data/redu_metadata.original.tsv`.
- Agents read the papers of the 161 MetaboLights / Workbench studies and of
  the 87 MassIVE studies (`fill/batch_*.json`, rules in
  `fill/INSTRUCTIONS.md`) and wrote one line per proposed value with a quote
  from the paper (`fill/out_*.jsonl`). `batch_0..7` / `out_0..7` are the
  MetaboLights and Workbench studies, `batch_8..12` / `out_8..12` the
  MassIVE studies; `batch_p*` / `out_p*` are the protocol papers of 1.7.
- `apply_fill.py` validates and applies them, always starting from the
  originals. A value is filled only where the cell was missing, only for
  biological samples, only when the paper states it for all samples of the
  study (or of one body part), and only in Pan-ReDU vocabulary. Proposals
  the agents flagged as doubtful are rejected. Every proposal and its status
  is in `fill_log.csv`.
- Fields that Pan-ReDU has no column for are kept per study in
  `paper_study_fields.csv`: platform provider, targeted vs untargeted, focus,
  annotation method, instrument, extraction as written.
- `rerun_filled.py` computes 1.3 and 1.4 on the same samples with the
  original metadata (**before**) and with the filled metadata plus the paper
  fields (**after**), for all studies, for MetaboLights / Workbench and for
  MassIVE. Its full printout is in `rerun_output.txt`.

### 1.7 Second pass: protocols described in another paper

Some papers do not describe their protocol and point to an earlier
publication ("as described previously").

- Candidate sentences were found by pattern in the papers of studies with
  "not stated" paper fields (54 papers); agents kept the ones that defer a
  metabolomics step and resolved the cited reference
  (`fill/protocol_refs_*.csv` -> `protocol_refs.csv`). 30 of the 47
  citations had no DOI in the reference list and were matched by title on
  Crossref; Loftfield 2016 was set by hand.
- 33 studies point to 37 publications. 12 were already in the repo's paper
  stores; the 25 others were opened in Chrome and added to Zotero
  (`protocol_refs_to_download.csv`). Sun 2021 (for MTBLS2945) has no PDF and
  was not used.
- Agents then read the protocol papers (`fill/INSTRUCTIONS_PROTOCOL_PASS.md`,
  `fill/batch_p*.json` -> `fill/out_p*.jsonl`). Only the deferred step is
  taken from the protocol paper, never subject-level fields, and nothing is
  taken when the protocol paper describes several procedures or a different
  matrix. In `paper_study_fields.csv` a "not stated" from the study's own
  paper is replaced by the value found in the protocol paper.

### 1.8 Experimental factors (`Factor`, `FactorCategory`, `FactorValue`)

A factor is what the authors varied or compared between samples (diet,
genotype, time point, ...). Pan-ReDU has no such field. Three columns were
added to both Pan-ReDU files (`apply_factor.py`, also called at the end of
`apply_fill.py`):

| Column | Level | Content |
| --- | --- | --- |
| `Factor` | study | factor names as declared, joined by "\|" |
| `FactorCategory` | study | their categories, joined by "\|" |
| `FactorValue` | sample | JSON `{factor: level}` |

- **MetaboLights** (`factors.py`): names from `Study Factor Name` in
  `i_Investigation.txt`, levels from the `Factor Value[...]` columns of
  `s_*.txt`, joined to the files through `a_*.txt`.
- **Workbench** (`factors.py`): `Factors` of `SUBJECT_SAMPLE_FACTORS` in the
  study JSON, joined on the raw file name or the sample ID.
- **MassIVE / GNPS**: read in the papers by agents for the 87 analysed
  studies (`factor/INSTRUCTIONS.md`, `factor/batch_*.json` ->
  `factor/out_*.jsonl`, log in `factor_massive.csv`). A factor needs a quote
  from the paper. The level of each sample is known only when a Pan-ReDU
  column carries it (e.g. body part, taxon) or when the file names encode it
  (a regular expression per level).
- **Categories** (`factor_cat.py`, keyword rules on the name; given by the
  agent for MassIVE): disease, treatment, diet, genotype, species, time,
  age, sex, tissue, environment, microbiome, subject, technical, group
  (unspecific names such as "Group"), other.
- **Analysis** (`factor_an.py`), on the same samples and distances as
  1.3: for each study and factor, the adjusted R2 of the factor levels inside
  the study; per category, the median over studies and the pooled
  within-study partial R2. A factor is tested when it has at least 2 levels
  of 2 samples and at most n/2 levels; numeric factors with more than 6
  values are cut in tertiles. "Design" combines all biological factors of a
  study (not technical, subject, group or other).

---

## 2. Results

### 2.1 Similar datasets (first run, MetaboLights / Workbench, human and mouse)

Groups of studies whose compound sets overlap by at least 50%, and what their
papers say they share:

| Group | Studies | What they share (from the papers) | What differs |
| --- | --- | --- | --- |
| A | 25 | Metabolon platform: methanol precipitation, four LC arms on a Q Exactive, Metabolon authentic-standard library. Unrelated labs in seven countries. All 18 with a paper confirmed (one inferred, MTBLS850). | Human plasma, serum, feces, urine, skin; mouse serum, liver, heart, brain, muscle, placenta; all designs |
| B | 13 | Yanagida / Kondoh lab (OIST, Kyoto): one in-house HILIC method on an LTQ Orbitrap, fixed list of about 130 compounds | Human blood, plasma, red cells; mouse tissues; ageing, fasting, frailty |
| ST000983-991 | 8 | One paper (Cajka et al. 2017): the same 126 plasma samples on nine instruments | Instrument only |
| Small groups | 2-3 each | Metabolon again (two pairs), Zora Biosciences lipidomics, Weljie lab, Uppsala / Swedish Metabolomics Centre, Griffin lab; two groups share only a targeted panel's compound classes | Organism, matrix, design |

The control set C shows the reverse: 18 studies that Pan-ReDU describes
identically (human, plasma or serum, C18) differ in targeted vs untargeted
approach, lipid-only vs global coverage, extraction chemistry (methanol,
Folch, MTBE, isopropanol, SPE) and annotation library.

### 2.2 Metadata fill

54,585 rows changed in both Pan-ReDU files; no existing value was
overwritten. 510 proposals accepted, 46 rejected:

- 35 because the study already has another value for that field: the paper
  says the value holds for all samples, Pan-ReDU says otherwise, and mixing
  the two inside one study creates a false within-study contrast (it made
  sex appear to explain 25% inside the Metabolon group before this rule);
- 7 because the paper's cohort is larger than the deposited samples;
- 4 single cases (pooled reference plasma among the samples, an assumed
  fasting state, an approximate solvent ratio, a country inferred from the
  animal supplier).

| Field | Studies filled | Cells filled | of which MassIVE studies | of which MassIVE cells |
| --- | --- | --- | --- | --- |
| Country | 144 | 44,535 | 15 | 2,343 |
| InternalStandardsUsed | 71 | 12,556 | 14 | 3,855 |
| SampleExtractionMethod | 42 | 11,607 | 15 | 3,831 |
| BiologicalSex | 43 | 8,483 | 9 | 1,254 |
| ChromatographyAndPhase | 39 | 7,834 | 38 | 7,834 |
| HealthStatus | 30 | 7,432 | 1 | 0 |
| SampleCollectionMethod | 50 | 7,369 | 11 | 1,748 |
| LifeStage | 9 | 4,007 | 0 | 0 |
| IonizationSourceAndPolarity | 17 | 3,310 | 17 | 3,310 |
| DOIDCommonName | 9 | 2,241 | 1 | 0 |
| ColonizationStatus | 20 | 1,481 | 5 | 548 |
| FastingStatus | 10 | 1,239 | 0 | 0 |
| Diet | 8 | 487 | 2 | 238 |

Extraction stays the weak point: many papers use solvents the Pan-ReDU
vocabulary cannot express (Folch, MTBE/methanol/water, 55% methanol,
two-step extractions), so those cells stay missing and the solvent is kept as
written in `paper_study_fields.csv`. For MassIVE, several linked papers are
generic GNPS method papers that only cite the dataset; four studies were
flagged as having no paper describing them (MSV000085256, MSV000080918,
MSV000084112, MSV000083500).

**Second pass (protocol papers).** Of the 33 studies, the protocol papers
settled 22 values in 16 studies: extraction for MTBLS90 and MTBLS1903,
internal standards for MTBLS833 and MTBLS2774, polarity for MSV000082972,
chromatography for MSV000088690, and 16 paper-field values, 14 of which
replaced a "not stated". For the other 17 studies the protocol paper did not
help: it describes another matrix or platform (He 2022, Liu 2020, Guo 2015,
Sellick 2011), several instrument generations (Metabolon papers for
MTBLS201), a solvent outside the vocabulary (55% methanol, Chaleckis 2014), a
step unrelated to the deposited data, or it defers again to a supplement.

All tables below come from the latest run, after both passes
(`make_tables.py` prints them from the result files into
`tables_latest.md`).

### 2.3 Variance explained, before and after the fill

"Samples" is the number of samples with a value; "across samples" the share
of variance explained on those samples; "within a study" the share left
after grouping by study, over the studies where the field takes more than
one value. Files: `r2_filled.csv`, `r2_filled_mtbls_mw.csv`,
`r2_filled_massive.csv` (each holds before and after; the tables below are
over all studies, the two other files give MetaboLights / Workbench and
MassIVE separately).

**Before the fill, all 280 studies (7,791 samples)**

| Field | Samples | Across samples | Within a study | Studies where it varies |
| --- | --- | --- | --- | --- |
| Study | 7,791 | 62.6% | n/a | n/a |
| Disease | 739 | 36.8% | 3.4% | 11 |
| Diet | 497 | 29.3% | 5.0% | 12 |
| Instrument | 7,791 | 24.6% | 37.2% | 24 |
| Extraction method | 3,325 | 20.1% | 14.3% | 8 |
| Body part | 6,786 | 18.8% | 24.3% | 39 |
| Internal standards | 643 | 16.3% | 4.9% | 2 |
| Country | 756 | 8.5% | 0.4% | 2 |
| Collection method | 3,555 | 6.7% | 31.6% | 10 |
| Colonization status | 90 | 6.3% | n/a | 1 |
| Organism | 7,575 | 5.7% | 31.7% | 25 |
| Fasting status | 587 | 5.6% | n/a | 1 |
| Chromatography | 6,857 | 4.9% | 34.9% | 49 |
| Life stage | 956 | 4.6% | -0.4% | 28 |
| Repository | 7,791 | 4.4% | n/a | 0 |
| Health status | 1,234 | 3.7% | -3.4% | 41 |
| Polarity | 6,238 | 2.8% | 69.7% | 114 |
| Sample type | 7,790 | 2.5% | 9.9% | 20 |
| Sex | 1,995 | 0.4% | -1.4% | 52 |

The paper fields (provider, focus, annotation method, targeted vs
untargeted) do not exist before the fill.

**After the fill, all 280 studies (7,791 samples)**

| Field | Samples | Across samples | Within a study | Studies where it varies |
| --- | --- | --- | --- | --- |
| Study | 7,791 | 62.6% | n/a | n/a |
| Internal standards | 2,605 | 45.9% | 4.9% | 2 |
| Platform provider (paper) | 4,780 | 45.2% | n/a | 0 |
| Disease | 1,029 | 41.9% | 3.4% | 11 |
| Instrument | 7,791 | 24.6% | 37.2% | 24 |
| Diet | 644 | 22.4% | 5.0% | 12 |
| Body part | 6,786 | 18.8% | 24.3% | 39 |
| Extraction method | 4,249 | 18.0% | 14.3% | 8 |
| Country | 5,288 | 16.7% | 0.4% | 2 |
| Annotation method (paper) | 4,569 | 8.0% | n/a | 0 |
| Organism | 7,575 | 5.7% | 31.7% | 25 |
| Collection method | 4,644 | 5.2% | 24.4% | 15 |
| Chromatography | 7,411 | 5.0% | 34.9% | 49 |
| Repository | 7,791 | 4.4% | n/a | 0 |
| Life stage | 1,182 | 4.3% | -0.4% | 28 |
| Focus (paper) | 6,181 | 4.2% | n/a | 0 |
| Health status | 2,123 | 3.9% | -3.4% | 41 |
| Fasting status | 959 | 3.7% | n/a | 1 |
| Polarity | 6,641 | 3.0% | 69.7% | 114 |
| Sample type | 7,790 | 2.5% | 9.9% | 20 |
| Colonization status | 608 | 2.3% | n/a | 1 |
| Targeted vs untargeted (paper) | 5,852 | 1.4% | n/a | 0 |
| Sex | 3,458 | 0.4% | -1.4% | 52 |

Reading notes:

- The "across samples" columns do not add up: fields overlap with each other
  and with study.
- "n/a" in "within a study": the field varies in fewer than two studies.
  "n/a" before the fill: no value, or a single one. Slightly negative values
  mean no effect.
- Fields with many levels (internal standards, provider, disease,
  instrument) are inflated across samples because they partly identify the
  study. Disease shows it: 42% across samples after the fill, 3% within a
  study.
- The fill mostly changes coverage, not the ranking. Over all studies
  country goes from 756 to 5,288 samples, internal standards from 643 to
  2,605, sex from 1,995 to 3,458, extraction from 3,325 to 4,249. Fields
  filled from a paper are uniform within a study, so they cannot add
  within-study signal; they move the across-samples share towards the study
  effect (internal standards 16% -> 46%, country 9% -> 17%). The only
  within-study value that changes is collection method (32% in 10 studies
  before, 24% in 15 after). The fields added from the papers (provider
  above all) are what change the picture.
- By repository (`r2_filled_mtbls_mw.csv`, `r2_filled_massive.csv`): in
  MassIVE the study explains about half as much (36% against 68%), the
  technical fields (provider, instrument, polarity) explain little, and
  body part alone captures 67% of the study effect on the samples where it
  is known (28% in MetaboLights / Workbench; provider captures 73% there
  and 32% in MassIVE).

### 2.4 Overlap between different studies, before and after the fill

Mean compound overlap between two groups from different studies: 0.085 in
MetaboLights / Workbench, 0.018 in MassIVE (more diverse organisms). Ratio =
overlap when the field matches / overlap when it differs
(`pair_overlap_filled*.csv`).

| Field matched | MTBLS/MW: same | MTBLS/MW: different | MTBLS/MW: ratio | MassIVE: same | MassIVE: different | MassIVE: ratio |
| --- | --- | --- | --- | --- | --- | --- |
| Platform provider (paper) | 0.414 | 0.060 | 6.9x | 0.031 | 0.022 | 1.4x |
| Extraction method, before fill | 0.329 | 0.060 | 5.4x | 0.031 | 0.013 | 2.3x |
| Extraction method, after fill | 0.292 | 0.071 | 4.1x | 0.028 | 0.016 | 1.8x |
| Instrument | 0.285 | 0.060 | 4.7x | 0.023 | 0.017 | 1.3x |
| Country, before fill | n/a | n/a | n/a | 0.025 | 0.015 | 1.7x |
| Country, after fill | 0.187 | 0.074 | 2.5x | 0.025 | 0.015 | 1.7x |
| Annotation method (paper) | 0.114 | 0.056 | 2.0x | 0.020 | 0.014 | 1.4x |
| Focus (paper) | 0.104 | 0.053 | 2.0x | 0.021 | 0.014 | 1.5x |
| Targeted vs untargeted (paper) | 0.092 | 0.068 | 1.4x | n/a (all untargeted) | | |
| Chromatography | 0.102 | 0.078 | 1.3x | 0.016 | 0.016 | 1.0x |
| Polarity | 0.103 | 0.079 | 1.3x | 0.018 | 0.005 | 3.3x |
| Body part | 0.087 | 0.081 | 1.1x | 0.047 | 0.020 | 2.4x |
| Organism | 0.083 | 0.088 | 0.9x | 0.065 | 0.018 | 3.7x |

Joint models (`pair_model_filled*.csv`). "Effect" is the gain in overlap when
the field matches, the others held fixed.

| Model | MTBLS/MW: R2 | MTBLS/MW: main effects | MassIVE: R2 | MassIVE: main effects |
| --- | --- | --- | --- | --- |
| Before fill, Pan-ReDU fields | 0.46 (72,721 pairs) | instrument +0.19; polarity +0.02; others 0.00 | 0.28 (4,036 pairs) | organism +0.02, polarity +0.02, body part +0.02; instrument 0.00 |
| Before fill, + extraction | 0.67 (12,845 pairs) | extraction +0.14, instrument +0.09, body part +0.06 | 0.27 (811 pairs) | body part +0.02, polarity +0.02, extraction +0.01 |
| After fill, Pan-ReDU fields, pairs with paper fields known | 0.55 (10,297 pairs) | instrument +0.21 | 0.24 (1,144 pairs) | organism +0.03, polarity +0.03, body part +0.01 |
| After fill, + paper fields | 0.78 (10,297 pairs) | provider +0.29; instrument drops to +0.04 | 0.26 (1,144 pairs) | organism +0.03, body part +0.01; provider +0.01 |
| After fill, + paper fields + extraction | 0.84 (4,348 pairs) | provider +0.27; instrument +0.05; extraction 0.00 | 0.08 (218 pairs) | too few pairs to read |

- **MetaboLights / Workbench.** Before the fill, instrument and extraction
  carry the model. After it, provider takes over and both collapse: they
  were proxies. Organism and body part have no measurable effect across
  studies.
- **MassIVE.** No technical field has an effect of the size seen in
  MetaboLights / Workbench, before or after the fill. Organism, body part and
  polarity lead, but the models explain only about a quarter of the overlap.
- The MassIVE joint models need a known body part, so they rest on the
  animal studies only: the cultures, plants and environmental studies have
  none and do not enter them. They do enter the overlap table above.
- All studies together, after the fill with paper fields: R2 0.66 on 19,416
  pairs; provider +0.27, organism +0.03, instrument +0.02.

### 2.5 Biology once the protocol is fixed, before and after the fill

`within_filled.py` -> `within_filled.csv`. Same two groups as 2.1.

**Group A (Metabolon; 25 studies, 1,593 samples, 1,248 compounds)**

| Field | Before: samples | Before: across the group | After: samples | After: across the group | Within a study (studies where it varies) |
| --- | --- | --- | --- | --- | --- |
| Study | 1,593 | 71.7% | 1,593 | 71.7% | n/a |
| Body part | 1,348 | 67.0% | 1,348 | 67.0% | 91.2% (5) |
| Organism | 1,593 | 17.4% | 1,593 | 17.4% | 89.2% (2) |
| Collection method | 705 | 15.2% | 885 | 39.4% | 97.1% (1) |
| Instrument | 1,593 | 3.6% | 1,593 | 3.6% | 10.9% (2) |
| Disease | 118 | 16.1% | 253 | 45.5% | 10.4% (3) |
| Life stage | 192 | 7.1% | 237 | 24.2% | 4.9% (3) |
| Diet | 270 | 30.7% | 270 | 30.7% | 0.2% (4) |
| Sex | 395 | 7.2% | 845 | 5.7% | -0.8% (4) |
| Polarity | 1,593 | 0.0% | 1,593 | 0.0% | -0.5% (25) |
| Country | 0 | n/a | 990 | 28.5% | n/a |
| Fasting status | 45 | n/a | 90 | 82.4% | n/a (2 studies in all) |
| Health status | 142 | n/a | 232 | 7.7% | n/a |

- Organism and body part together explain 72% across the group, and 94% with
  study added (first run).
- Body part dominates, before and after the fill: 67% across the group and
  91% within the five studies that have several matrices. Collection method
  is the same signal (it follows the matrix).
- The fill does not change any within-study number: a value read from a
  paper is the same for all samples of a study. It raises the across-group
  share of disease, life stage, country and fasting status, but each of
  those values now marks one or two studies, so they describe the study, not
  the biology. Within a study, disease reaches 10% and life stage 5%; sex
  and diet stay at zero.
- Only 41 compounds are present in at least 80% of the samples of every
  matrix, against 801 for at least one matrix (`prev_A.csv`).

**Group B (Yanagida; 13 studies, 571 samples, 188 compounds)**

| Field | Before: samples | Before: across the group | After: samples | After: across the group | Within a study (studies where it varies) |
| --- | --- | --- | --- | --- | --- |
| Polarity | 514 | 51.4% | 514 | 51.4% | 99.0% (11) |
| Study | 571 | 18.1% | 571 | 18.1% | n/a |
| Organism | 571 | 12.6% | 571 | 12.6% | -3.0% (1) |
| Body part | 526 | 8.0% | 526 | 8.0% | -3.3% (6) |
| Extraction method | 60 | n/a | 289 | 6.4% | n/a |
| Sex | 90 | -1.1% | 135 | 6.1% | -3.6% (3) |
| Life stage | 90 | 0.0% | 132 | 2.6% | -3.6% (1) |
| Health status | 22 | n/a | 316 | 0.3% | n/a |

The fixed compound list hides the matrix: polarity explains 99% of
within-study variance and body part nothing, before and after the fill.

---

### 2.6 Experimental factors

**Coverage**

| | MetaboLights | Workbench | MassIVE |
| --- | --- | --- | --- |
| Studies with `Factor` | 1,590 | 1,994 | 66 of 87 read |
| Pan-ReDU rows with `Factor` | 233,741 | 180,782 | 21,285 |
| Rows with `FactorValue` | 213,016 | 164,280 | 14,997 |

- All Pan-ReDU rows of the analysed MetaboLights / Workbench studies were
  matched to their factor levels. 79 Workbench studies outside the analysis
  have no file-name match.
- MassIVE: 130 factors accepted in 66 studies; 21 rejected because they have
  a single level in the study; 13 studies have no design in their paper
  (tool or resource papers). The level per sample is known for 79 of the 130
  factors (56 through a Pan-ReDU column, 23 through file names).
- Most frequent categories over all studies: treatment (1,393 studies),
  tissue (1,354), genotype (764), group (666), time (636), disease (466).

**Within a study: how much do the declared factors explain?**

Of the 280 analysed studies, 253 have a `Factor` and 233 a `FactorValue`.
598 factors could be tested in 214 studies; 109 of them have no result
because all samples of the study have the same compound set.

| Category | Studies | Median adj. R2 | Factors with R2 > 0.1 | Pooled within-study partial R2 |
| --- | --- | --- | --- | --- |
| **MetaboLights / Workbench** | | | | |
| design (all biological factors) | 138 | -0.7% | 19% | -8.5% |
| tissue | 13 | 2.0% | 29% | 2.0% |
| time | 37 | 1.5% | 34% | -3.5% |
| diet | 10 | 2.6% | 27% | 0.3% |
| genotype | 15 | 0.2% | 25% | -2.0% |
| treatment | 34 | -0.9% | 22% | -4.4% |
| disease | 60 | -1.5% | 13% | -4.0% |
| age | 37 | -3.6% | 12% | -6.1% |
| sex | 34 | -2.3% | 6% | -2.8% |
| technical | 27 | -5.9% | 23% | -6.8% |
| **MassIVE** | | | | |
| design (all biological factors) | 34 | 10.2% | 51% | 28.9% |
| tissue | 13 | 25.9% | 85% | 23.8% |
| species | 9 | 20.5% | 78% | 24.3% |
| environment | 4 | 7.6% | 33% | 4.7% |
| treatment | 5 | 7.3% | 40% | 5.5% |
| diet | 3 | 4.5% | 33% | 14.4% |
| disease | 9 | 2.6% | 22% | -0.2% |
| time | 6 | 0.3% | 17% | -0.6% |

Negative values are adjusted R2 below zero: the factor explains less than
chance. All categories are in `factor_category.csv`, each study and factor
in `factor_within.csv`.

- **MetaboLights / Workbench:** the design the authors chose explains nothing
  of the annotated compounds in most studies (median about 0, 19% of factors
  above 10%). The annotation table is largely the same for all samples of a
  study.
- **MassIVE:** the design explains 29% of the within-study variance, and
  almost all of it comes from two kinds of factor: tissue (median 26%) and
  species (21%). Disease and time stay near zero there too.
- Individual studies can show strong factors: time point in MTBLS206 (93%),
  diet in MTBLS9365 (77%), genotype in MTBLS3317 (48%).

**Across studies**

| Label | All | MetaboLights / Workbench | MassIVE |
| --- | --- | --- | --- |
| study | 62.7% | 68.2% | 35.9% |
| `FactorCategory` (set of categories of the study) | 35.6% | 41.2% | 23.1% |
| any single category present or not | below 2% | below 2% | below 2% |

The set of categories has 117 values for 253 studies, so it mostly
re-identifies the study. Knowing which kind of factor a study varies says
nothing about its compounds (`factor_across.csv`).

### 2.7 Structure identifiers on the molecular annotations

The overlap analysis only sees annotations that carry an InChIKey
(`annot_coverage.py` -> `annot_coverage.csv`, one row per sample).

- **Samples queried:** the 12,155 samples drawn from the selected studies
  (at most 15 per study x body part x chromatography x polarity) and sent to
  the KG. 11,531 of them have at least one molecular annotation.
- **Samples compared:** the 7,791 of those that entered the variance and
  overlap analysis: at least 10 distinct compounds with an InChIKey and,
  for MetaboLights / Workbench, human or mouse.

An annotation is counted once per sample it is linked to. InChI, InChIKey
and SMILES count when the annotation links to a node of that type with a
non-empty value; ChEBI counts when it links to a ChEBI class.

**Samples compared**

| | Samples | Annotations | InChI | InChIKey | SMILES | ChEBI | At least one | All four |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| All | 7,791 | 3,405,110 | 65.0% | 64.8% | 66.2% | 66.7% | 72.6% | 59.0% |
| MetaboLights | 5,971 | 2,913,223 | 64.6% | 64.6% | 66.1% | 68.3% | 71.6% | 61.2% |
| Workbench | 240 | 85,505 | 80.9% | 87.9% | 80.9% | 57.6% | 91.3% | 54.1% |
| MassIVE / GNPS | 1,580 | 406,382 | 64.7% | 61.0% | 63.2% | 57.4% | 75.2% | 43.9% |

**Samples queried**

| | Samples | Annotations | InChI | InChIKey | SMILES | ChEBI | At least one | All four |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| All | 11,531 | 7,371,420 | 31.7% | 31.6% | 32.4% | 49.3% | 52.5% | 28.5% |
| MetaboLights | 8,629 | 6,707,799 | 29.7% | 29.8% | 30.6% | 49.4% | 51.3% | 27.8% |
| Workbench | 481 | 230,847 | 30.0% | 32.6% | 30.0% | 34.1% | 46.6% | 20.0% |
| MassIVE / GNPS | 2,421 | 432,774 | 62.8% | 59.1% | 61.5% | 56.2% | 73.6% | 42.6% |

These figures are from the KG after the re-mapping of MetaboLights and
Workbench (20 Nov 2026), which added three lookups
(`mapping/raw_to_csv_transformations.md`):

- **Workbench:** InChI and SMILES fetched from PubChem by InChIKey when the
  study gives no PubChem CID (0% -> 80.9% of the compared annotations).
- **MetaboLights:** ChEBI found from the InChI, or the SMILES, when the MAF
  has no ChEBI ID.
- **MetaboLights:** ChEBI found from the metabolite name when both fail.
  This is the main gain over the queried samples (ChEBI 28.1% -> 49.4%).
  A ChEBI found by name is not a structure: where it can be checked, it
  agrees with the structure of the line in 83% of the cases.

The set of compared samples was drawn before the re-mapping and is
unchanged.

- The compared samples are a favourable subset: they were kept because they
  have InChIKeys. Over the queried samples, two thirds of the annotations
  have no InChI, InChIKey or SMILES, and 2,015 samples have annotations but
  no InChIKey at all (1,776 MetaboLights, 226 Workbench, 13 MassIVE).
- 55 of 266 MetaboLights studies and 13 of 26 Workbench studies have no
  InChIKey; 78 and 9 have one on at least 90% of their annotations.
- Counting any of the four identifiers instead of InChIKey alone adds
  little over the compared samples (72.6% against 64.8%). Over the queried
  samples it adds much more (52.5% against 31.6%), almost all of it
  MetaboLights annotations whose only identifier is a ChEBI found by name.
- Whole KG, counting each annotation node once (6,378,266 nodes, most of
  them linked to several samples): InChI 15.8%, InChIKey 16.2%, SMILES
  17.0%, ChEBI 31.0%, at least one 34.8%. The count per sample over the
  whole KG was not run.

**The 10% most intense features of the compared samples**
(`top_features.py` -> `top_features.csv`)

Intensities come from the feature tables in `data_retriever/`: the sample
columns of the MetaboLights MAF, `MS_METABOLITE_DATA` of the Workbench JSON,
and for MassIVE the GNPS jobs linked to the dataset (FBMN quantification
table, or for classical networking the summed precursor intensity of each
cluster per file). A feature is a row with a non-zero intensity in the
sample; the top 10% is taken per sample and per table. In MetaboLights and
Workbench every row of the table is an annotation; in MassIVE a feature is
annotated when it has a library hit, and the identifier shares are over the
annotated features.

| | Samples | Features | Annotated | InChI | InChIKey | SMILES | ChEBI | At least one | All four |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **All features** | | | | | | | | | |
| MetaboLights | 5,971 | 3,570,969 | 100% | 57.6% | 57.2% | 63.2% | 60.8% | 65.9% | 52.0% |
| Workbench | 240 | 85,505 | 100% | 0.0% | 87.9% | 0.0% | 53.9% | 87.9% | 0.0% |
| MassIVE / GNPS | 794 | 5,632,214 | 11.8% | 70.4% | 70.4% | 68.7% | 59.0% | 79.6% | 47.8% |
| **Top 10% by intensity** | | | | | | | | | |
| MetaboLights | 5,971 | 361,705 | 100% | 64.0% | 63.3% | 70.9% | 69.0% | 75.1% | 57.2% |
| Workbench | 240 | 8,666 | 100% | 0.0% | 88.9% | 0.0% | 75.3% | 88.9% | 0.0% |
| MassIVE / GNPS | 794 | 563,656 | 18.2% | 67.4% | 68.3% | 66.9% | 59.4% | 78.1% | 46.8% |

- MetaboLights: the most intense annotations are better identified (at
  least one identifier 75.1% against 65.9%; ChEBI 69.0% against 60.8%).
- Workbench: InChIKey is unchanged, ChEBI rises from 53.9% to 75.3%.
- MassIVE: intense features are more often annotated (18.2% against 11.8%
  have a library hit), but an annotated intense feature is not better
  identified than another.
- Only 794 of the 1,580 compared MassIVE samples are found in the feature
  table of a linked GNPS job. Feature counts differ from the tables above:
  they are read from the source tables, not from the KG.

### 2.8 Variance explained with only the 10% most intense features

Same statistics as 2.3, but a sample is described only by the compounds of
its 10% most intense features (`var_top.py` -> `r2_top*.csv`, compounds from
`top_features.py`). Metadata are the filled Pan-ReDU plus the paper fields;
no before-fill version was computed for this run. Both columns use the
same 5,492 samples of 182 studies
(4,703 MetaboLights, 165 Workbench, 624 MassIVE): those with at least 5
compounds with an InChIKey in their top 10%. Median compounds per sample:
250 with all features, 29 in the top 10%.

**MetaboLights / Workbench (156 studies, 4,868 samples)**

| Field | Samples | Across: all features | Across: top 10% | Kept | Within study: all | Within study: top 10% | Studies where it varies |
| --- | --- | --- | --- | --- | --- | --- | --- |
| study | 4,868 | 72.1% | 58.1% | 81% |  |  |  |
| **Technical** | | | | | | | |
| paper: provider | 3,213 | 52.8% | 37.6% | 71% |  |  | 0 |
| internal standards | 1,309 | 67.8% | 50.9% | 75% |  |  | 0 |
| mass spectrometer | 4,868 | 36.6% | 26.4% | 72% | 54.7% | 34.4% | 12 |
| extraction | 3,070 | 19.7% | 13.6% | 69% |  |  | 0 |
| chromatography | 4,826 | 6.5% | 4.0% | 62% | 34.3% | 16.4% | 45 |
| polarity | 4,341 | 3.5% | 2.1% | 60% | 73.4% | 44.0% | 89 |
| **Biological** | | | | | | | |
| body part | 4,545 | 24.4% | 21.4% | 88% | 42.6% | 39.1% | 25 |
| organism | 4,868 | 1.5% | 1.2% | 80% | 45.2% | 20.9% | 4 |
| disease | 588 | 46.3% | 38.9% | 84% | 6.0% | 4.5% | 5 |
| diet | 472 | 34.0% | 29.2% | 86% | 0.2% | 5.4% | 7 |
| sex | 2,261 | 0.6% | 0.5% | 83% | -1.5% | -0.4% | 31 |
| health status | 1,355 | 5.0% | 4.4% | 88% | -4.1% | -1.3% | 16 |
| life stage | 803 | 6.2% | 5.3% | 85% | -2.8% | -1.8% | 16 |

**MassIVE (26 studies, 624 samples)**

| Field | Samples | Across: all features | Across: top 10% | Kept | Within study: all | Within study: top 10% | Studies where it varies |
| --- | --- | --- | --- | --- | --- | --- | --- |
| study | 624 | 66.6% | 49.7% | 75% |  |  |  |
| **Technical** | | | | | | | |
| paper: provider | 287 | 38.1% | 27.1% | 71% |  |  | 0 |
| internal standards | 408 | 46.1% | 32.1% | 70% |  |  | 0 |
| mass spectrometer | 624 | 19.8% | 15.2% | 77% |  |  | 1 |
| extraction | 272 | 21.2% | 16.3% | 77% | 33.4% | 15.0% | 2 |
| chromatography | 508 | 15.7% | 12.5% | 80% |  |  | 0 |
| polarity | 489 | 2.2% | 1.5% | 68% |  |  | 1 |
| **Biological** | | | | | | | |
| body part | 438 | 43.4% | 37.2% | 86% | 40.8% | 36.5% | 6 |
| organism | 510 | 41.4% | 34.6% | 84% | -8.8% | 25.2% | 6 |
| disease | 61 | 44.1% | 30.2% | 68% |  |  | 0 |
| diet | 52 | 57.6% | 48.0% | 83% | 15.9% | 32.2% | 2 |
| sex | 368 | 14.4% | 11.9% | 83% | -2.5% | -1.5% | 5 |
| health status | 58 | 31.3% | 22.5% | 72% |  |  | 0 |
| life stage | 45 | 29.9% | 18.3% | 61% | -3.0% | -2.7% | 2 |

"Kept" is top 10% divided by all features. With 29 compounds instead of 250
the distances are noisier, so every value drops; the comparison is in how
much each field keeps. "Within study" is empty when the field varies in
fewer than two studies. The figures over all 182 studies are only in
`r2_top.csv`.

- **MetaboLights / Workbench:** technical fields lose more than biological
  ones. They keep 60 to 75%, biological fields 80 to 88%. Within a study
  the gap is larger: polarity goes from 73% to 44%, instrument from 55% to
  34%, chromatography from 34% to 16%, while body part only goes from 43%
  to 39%.
- **MetaboLights / Workbench:** the ranking does not change. Study still
  explains 58%, and provider (38%) and instrument (26%) are still above
  body part (21%).
- **MassIVE:** no such gap (technical fields keep 68 to 80%, biological
  ones 61 to 86%), on few samples: health status, disease and life stage
  have 45 to 61 samples. Body part (37%) and organism (35%) stay above
  provider (27%) and instrument (15%).
- Sex, health status and life stage stay at zero within a study in both.
  Diet rises from 0% to 5% in MetaboLights / Workbench (7 studies) and from
  16% to 32% in MassIVE (2 studies).

So the most intense compounds are less tied to the method than the full
list, but they are still mostly the same within a study: presence or
absence of an abundant compound does not separate sexes or health states.
That would need the intensities themselves.

**Where the intensities are.** The KG does not hold them (the mapping
writes the abundance column empty); they are in the source tables:

| Source | File | Content |
| --- | --- | --- |
| MetaboLights | `data_retriever/mtbls_study/<study>/m_*.tsv` | one column per sample, one row per annotated metabolite |
| Workbench | `data_retriever/mw_study/<study>/<study>.json`, `MS_METABOLITE_DATA` | one value per metabolite and sample, with `Units` |
| MassIVE, FBMN | `data_retriever/gnps_jobs/<pmid>/<task>/quantification_table_reformatted/*.csv` | peak area per feature and file |
| MassIVE, classical networking | `data_retriever/gnps_jobs/<pmid>/<task>/clusterinfo/*` | precursor intensity per spectrum |

`top_features.py` already matches the columns of these tables to the
Pan-ReDU samples and only keeps the rank. Intensities are not comparable
between studies (units and processing differ), so they can be used within a
study or as ranks within a sample.

### 2.9 ENVO biome and material

`ENVOEnvironmentBiome` and `ENVOEnvironmentMaterial` (with their `...Index`
ENVO IDs) are the two ENVO fields Pan-ReDU uses; before this pass they held
1,373 and 4,878 of 465,380 rows, none on human or laboratory-animal samples.

**Method.** Agents read the papers of the 248 compared studies that have a
paper (32 have none) (`envo/INSTRUCTIONS.md`, `envo/batch_*.json` ->
`envo/out_*.jsonl`). Every value is looked up in `Ontology/envo.owl`
(`envo_terms.py`): the biome must be an ENVO biome class, the material an
ENVO environmental material class. `apply_envo.py` checks the ID, the label
and the class, fills only empty cells, and rejects a value when the study
already has another one. Conventions used when the paper gives no site:

- human subjects: urban biome when recruited in a city, a city hospital or a
  university; village biome when stated rural; else anthropogenic
  terrestrial biome;
- laboratory animals, cell and microbial cultures: anthropogenic terrestrial
  biome;
- material by matrix: blood plasma material, blood material (serum, whole
  blood, cells), urine, fecal, saliva material..., organic material for
  solid tissue, cell culture, single strain cell culture, plant matter.

**Fill.** 515 values accepted (130 stated in the paper, 385 by convention),
1 rejected, 32 notes (value varies inside the study, or the paper does not
describe the dataset). 72,035 Pan-ReDU rows changed (log in `envo_log.csv`).

| | Compared samples before | after | Studies filled | Values |
| --- | --- | --- | --- | --- |
| `ENVOEnvironmentBiome` | 110 | 6,256 of 7,791 | 225 | 17 |
| `ENVOEnvironmentMaterial` | 69 | 5,967 of 7,791 | 231 | 20 |

Biome: anthropogenic terrestrial 4,240 samples (154 studies), urban 1,784
(65), tropical marine coral reef 60, village 58 (3); the other 13 biomes are
MassIVE field studies. Material: organic material 1,595, blood plasma 1,327,
blood 1,261, fecal 707, urine 239, plant matter 215, single strain cell
culture 157, cell culture 118.

**Variance explained** (same statistics as 2.3, after the fill)

| Field | All | MetaboLights / Workbench | MassIVE | Within study |
| --- | --- | --- | --- | --- |
| study | 62.6% | 68.4% | 36.3% | |
| body part (for comparison) | 18.8% | 19.3% | 21.4% | 24.3% |
| `ENVOEnvironmentMaterial` | 6.1% | 5.8% | 9.9% | 16.8% (25 studies) |
| `ENVOEnvironmentBiome` | 2.0% | 1.7% | 5.0% | 13.3% (2 studies) |

With the 10% most intense features (2.8), on 5,492 samples:

| Field | Across: all features | Across: top 10% | Within study: all | Within study: top 10% |
| --- | --- | --- | --- | --- |
| `ENVOEnvironmentMaterial` | 8.0% | 7.1% | 26.4% | 26.4% |
| `ENVOEnvironmentBiome` | 3.1% | 2.1% | -3.0% (2 studies) | 11.3% |
| MassIVE only: material | 19.2% | 15.9% | 49.7% (2 studies) | 33.5% |
| MassIVE only: biome | 17.4% | 12.9% | | |

- The biome explains almost nothing (2%). In MetaboLights / Workbench it has
  three values, and whether a human cohort is "urban" or "anthropogenic
  terrestrial" mostly reflects how precisely the paper names the recruitment
  site. It only carries information in MassIVE (5%, and 17% on the samples
  with a feature table), where real biomes differ.
- The material explains 6% across samples and 17% within a study. It is a
  coarser body part: body part explains 19% and 24%. It keeps its
  within-study share with the most intense features (26%), like body part.
- Before the fill the biome showed 29.7% on 110 MassIVE samples; that was
  five field studies with different biomes, not comparable to the full set.

## 3. What this means

- For author-deposited annotations (MetaboLights, Workbench), the fields that
  best predict the annotated metabolome are the platform provider and its
  annotation library. Pan-ReDU records neither; instrument and extraction
  only stand in for them.
- For uniformly re-annotated data (MassIVE / GNPS), the provider barely
  matters and organism and body part lead. Uniform annotation removes most
  of the platform effect.
- Body part is the most important biological field in both, then organism.
- To study biological drivers in MetaboLights / Workbench, compare within one
  platform group. Group A (Metabolon) is the best candidate: one protocol,
  many matrices, two organisms.

- The declared experimental factors do not change this picture: within a
  study they matter only when they are a tissue or a species, i.e. the same
  two fields that lead across studies.

- About a third of the annotations of the compared samples have no
  InChIKey and are not seen by this analysis (2.7). Over all queried samples
  it is two thirds.
- Keeping only the 10% most intense features lowers the weight of the
  technical fields more than of the biological ones, most clearly within a
  study (polarity 73% -> 44%, instrument 54% -> 32%, body part 42% -> 39%).
  The ranking stays the same: study, provider and instrument before body
  part (2.8).
- Sex, health status and life stage explain nothing within a study, with all
  features or with the most intense ones. Presence or absence is not enough
  for them; the next step is to use the intensities within each study.

- The ENVO biome does not help for human and laboratory studies: nearly all
  fall in two anthropogenic biomes. The ENVO material behaves as a coarse
  body part (2.9).

## 4. Limits

- ENVO biome and material: 385 of the 515 values come from a convention, not
  from a statement in the paper. For human cohorts the choice between urban
  and anthropogenic terrestrial biome depends on what the paper says about
  recruitment. Solid tissues all share "organic material" because ENVO has
  no tissue classes. Values were not checked by hand.

- The top 10% analysis uses 5,492 of the 7,791 compared samples. Only 794 of
  the 1,580 MassIVE samples are found in the feature table of a linked GNPS
  job, and for classical networking the intensity is the summed precursor
  intensity of the MS/MS spectra, a rough proxy.
- With 29 compounds per sample instead of 250, distances are noisier and all
  variance shares drop; only the relative drop between fields is
  interpretable.

- Factor categories come from keyword rules on free-text names; "group" and
  "other" hold 19% of the names. MassIVE factors were read by agents and
  not checked by hand; their file-name rules were not verified sample by
  sample, and 51 of the 130 factors have no level per sample.
- The three new columns (`Factor`, `FactorCategory`, `FactorValue`) are in the filled files only; the
  RML mapping does not use them and the KG has not been rebuilt.

- Annotations are presence/absence. Sex, age, diet and disease mostly change
  concentrations, so their effect is underestimated here.
- In the first run, 48 of 202 studies had near-identical compound sets across
  their samples (study-wide annotation tables), which hides within-study
  effects.
- MetaboLights / Workbench: human and mouse only. MassIVE: 87 studies, 57 of
  them other organisms, so its organism field has 237 values and the two
  repositories are not compared on the same organisms.
- MassIVE paper fields are thin: the provider is known for 790 of 1,580
  samples in 13 values, three of them inferred as "in-house: UCSD" from an
  ethics statement; all studies are untargeted.
- At most 15 samples per study x body part x chromatography x polarity.
- Variance shares are descriptive; no permutation tests were run.
- The paper-derived values were extracted by agents and not checked by hand.
  Country is often inferred from affiliations, and for animal studies it is
  the housing lab.
- Section 2.1 (the groups of similar studies) comes from the first run and
  was not recomputed with the MassIVE studies.
- A value filled from a paper is uniform within a study, so the fill cannot
  reveal within-study effects; it only extends coverage across studies.
- `DOIDOntologyIndex` was not filled alongside `DOIDCommonName`. Derived
  columns (`Polarity`, `IonizationSource`, `iri_source`, `iri_ms`) were
  recomputed in the derived CSV. The KG has not been rebuilt from the filled
  files.

## 5. Files

| File | Content |
| --- | --- |
| `meta.py`, `sel.py`, `an.py`, `pairs_an.py`, `within.py` | first run |
| `sel_massive.py` | adds the 87 MassIVE studies |
| `apply_fill.py`, `rerun_filled.py`, `rerun_output.txt` | fill, before/after rerun, its printout |
| `within_filled.py`, `within_filled.csv` | before/after analysis inside groups A and B |
| `make_tables.py`, `tables_latest.md` | README tables printed from the latest result files |
| `dp.rq`, `st.rq` | SPARQL: studies with papers, GNPS tasks with papers |
| `studies.csv`, `study_paper.csv`, `msv_studies.csv`, `msv_selected.csv`, `msv_paper.csv` | study fingerprints, study -> paper file |
| `sub.parquet`, `pairs.parquet` (`*_run1` = first run) | selected samples, sample -> compound |
| `r2.csv` | variance explained, first run |
| `r2_filled*.csv` | variance explained before and after the fill (all, `_mtbls_mw`, `_massive`) |
| `strata.csv`, `studypairs*.parquet`, `pair_overlap_filled*.csv`, `pair_model_filled*.csv` | study-pair analysis |
| `clusters.csv`, `prev_A.csv`, `prev_B.csv` | similar-study groups, compound prevalence per matrix |
| `papers_*.csv`, `extract_*.csv` | paper check of the groups and the control set |
| `fill/`, `fill_log.csv`, `paper_study_fields.csv` | metadata fill: inputs, proposals, log, paper-only fields |
| `factors.py`, `factor_study.csv`, `factor_sample.csv` | factors of MetaboLights / Workbench studies, per study and per sample |
| `factor/`, `factor_massive.csv` | factors of MassIVE studies read in the papers: inputs, outputs, log |
| `factor_cat.py`, `apply_factor.py` | factor name -> category; writes `Factor`, `FactorCategory`, `FactorValue` in both Pan-ReDU files |
| `top_features.py`, `top_features.csv`, `top_features_output.txt`, `compared_samples.csv` | identifiers among the 10% most intense features of the compared samples |
| `var_top.py`, `var_top_output.txt`, `r2_top*.csv`, `top_compounds.parquet` | variance per field with the 10% most intense features only |
| `envo_terms.py`, `envo_terms.tsv`, `envo/`, `apply_envo.py`, `envo_log.csv` | ENVO biome and material: term lookup, paper pass, fill, log |
| `annot_coverage.py`, `annot_coverage.csv` | share of annotations with InChI, InChIKey, SMILES, ChEBI, per sample |
| `factor_an.py`, `factor_output.txt`, `factor_within.csv`, `factor_category.csv`, `factor_across.csv` | factor analysis and its results |
| `protocol_refs.csv`, `protocol_refs_to_download.csv`, `protocol_refs_lookup.jsonl` | papers that defer their protocol, the cited publications, their status in the collection |
