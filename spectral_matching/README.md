# Linking GNPS spectra back to their raw MassIVE scans

These scripts take the spectra a GNPS job networked (its exported MGF) and look
for the raw MS2 scans they came from in the mzML/mzXML files of the MassIVE
dataset (MSV) the paper cites.

| Script | Role |
|---|---|
| `gnps_filters.py` | Reproduces the peak filters GNPS applies (classical MN and FBMN differ) and reads the job's matching parameters (fragment tolerance, minimum matched peaks, minimum cosine). |
| `find_similar_spectrum.py` | One MGF against one directory of mzML/mzXML files, by greedy cosine (GPU with SimMS, or CPU with matchms). |
| `batch_similar_spectra.py` | Every GNPS task of the job CSV against its MassIVE dataset(s). FBMN and classical MN tasks both use matchms' greedy cosine. Spectral matching only: SPLASH is no longer supported. Results go to `similarity_results/`. |

## Running the batch on the LLM job CSV

```bash
uv run python batch_similar_spectra.py \
    --jobs-csv ../data_retriever/job_massive_llm.csv \
    --summary-csv similarity_results/summary_llm.csv \
    --combined-json similarity_results/all_matches_llm.json
```

`--jobs-csv` already defaults to `job_massive_llm.csv`. Add `--dry-run` to list
what would run and why the other pairs are skipped.

**Results already on disk are not recomputed.** A task/dataset pair whose
`similarity_results/<MSV>/<task>.json` holds a cosine result is reported as
done. Only `--overwrite` recomputes it. Old SPLASH results (`method: splash`)
are recomputed by cosine.

On 2026-11-09, after the resumed run, 554 task/dataset pairs were done. The
dry run reports these other pairs as skipped:

| Reason | Pairs |
|---|---:|
| MassIVE dataset has no mzML/mzXML (no open raw data) | 88 |
| MassIVE dataset not downloaded | 28 |
| No query MGF in task | 2 |

An earlier dry run (408 pairs done) also listed tasks that were not
downloaded (236), unsupported workflows such as library search, MassQL or FASST
(46), and an unreadable, empty `params.xml` (9). The current dry run no longer
reports these reasons.

## Matching like GNPS did

Before comparing, both sides must look like the spectra GNPS compared.

- **Classical MN** (METABOLOMICS-SNETS, classical_networking_workflow). The
  `main_specnets` binary filters the spectra. With `WINDOW_FILTER`, a peak is
  kept only if it is among the 6 most intense peaks within ±50 Da of it. With
  `FILTER_PRECURSOR_WINDOW`, peaks between precursor − 17 Da and precursor +
  15 Da are removed. The exported MGF is already filtered, so only the raw
  scans are filtered before matching. `batch_similar_spectra.py` matches these
  tasks by cosine, like FBMN tasks (SPLASH is no longer used). Cosine also finds MS-Cluster consensus
  spectra, which SPLASH never can. Queries with fewer peaks than
  `--min-matched-peaks` (6) can no longer match: on MSV000083134, 44 of the 863
  queries SPLASH matched hold only 1 to 5 peaks.
- **METABOLOMICS-SNETS-MZMINE** (GNPS1, the FBMN predecessor). It runs
  `main_specnets`, so the classical filters apply, but its exported
  `spectra/specs_ms.mgf` is the unfiltered MZmine input: on all 11 tasks,
  neither filter is visible although `params.xml` switches both on. Queries
  are therefore filtered like the raw scans. How the MGF was downloaded is in
  `data_retriever/README.md` ("Downloading one task file").
- **FBMN** (`filter_spectra.py`). Keeps the 6 most intense peaks of each fixed
  50 Da bucket, then drops peaks within ±20 Da of the precursor. Both steps
  depend on `FILTER_PRECURSOR_WINDOW` alone. The exported MGF is *unfiltered*,
  so queries and raw scans are both filtered.
- **Matching parameters.** Both workflows score pairs with the same three
  parameters, read by `gnps_filters.matching_settings()`. GNPS1 names are
  `tolerance.Ion_tolerance`, `MIN_MATCHED_PEAKS` and `PAIRS_MIN_COSINE`. GNPS2
  names (`fragment_tolerance`, `networking_min_matched_peaks`,
  `networking_min_cosine`) are mapped onto them by `read_gnps2_params()`. With
  `--gnps-params`, `find_similar_spectrum.py` uses the job's fragment tolerance
  and minimum matched peaks unless `--tol` / `--min-matched-peaks` are given.
  The score threshold stays at 0.9 (`--score-threshold`), because we look for
  the *same* scan, not for a network neighbour (GNPS edges start at 0.7).

```bash
# FBMN, GNPS1
python find_similar_spectrum.py task/spectra/specs_ms.mgf MSVxxxx/peak \
    --gnps-params task/params.xml --output hits.json
# FBMN, GNPS2
python find_similar_spectrum.py task/nf_output/clustering/specs_ms.mgf MSVxxxx/raw \
    --gnps-params task/job_parameters.yaml --output hits.json
```

## Why matchms

`batch_similar_spectra.py` scores only with matchms' greedy cosine
(`CosineGreedy`, intensity power 1.0). Of the scorers tried, it gives the best
matching coverage in a relatively fair amount of time: the binned upper-bound
pre-filter discards nearly every reference/query pair before the exact cosine is
computed.

Two other scorers were tried and dropped from the batch:

- **BLINK** (Harwood et al., *Sci. Rep.* 2023, doi:10.1038/s41598-023-40496-9),
  still available as `find_similar_spectrum.BlinkIndex`: binned cosine on
  square-root intensities, no one-to-one peak matching. On MSV000082678 it
  matches 1,957 queries, against 2,817 for matchms. The gap comes from the
  intensity power, not the binning: matchms at power 0.5 matches 1,956.
- **ms-entropy** flash entropy search (Li & Fiehn, *Nat. Methods* 2023,
  doi:10.1038/s41592-023-02012-9), still available as
  `find_similar_spectrum.EntropyIndex`. Its mandatory peak cleaning removes
  small peaks, so more spectra fall under `--min-matched-peaks`: it matches even
  fewer classical queries than BLINK (1,474 against 1,640 on MSV000083134).

## GPU scoring (SimMS)

`find_similar_spectrum.py` scores pairs with **SimMS** (Onoprishvili et al.,
*Bioinformatics* 2025, doi:10.1093/bioinformatics/btaf081), a CUDA version of
matchms' `CosineGreedy`. SimMS assigns one GPU thread to each
reference/query pair. `--backend auto` (the default) uses it when SimMS and a
CUDA device are available. `--backend cpu` keeps the matchms path, which uses a
binned upper-bound pre-filter and a process pool.

The GPU output equals the CPU output. SimMS is within ±0.001 of matchms for
99.99% of pairs, and the remaining pairs are rescored with matchms:

- pairs SimMS flags as *overflow* (more candidate peak pairs than `--match-limit`);
- pairs scoring within 0.001 of the threshold (float32 rounding at the tolerance edge);
- every candidate pair with a spectrum longer than `--n-max-peaks` (SimMS would
  silently truncate it).

With a precursor tolerance, queries are sorted by precursor m/z and sent in
chunks of `--batch-size`. Each chunk is paired only with the references in its
precursor windows, so the full R × Q grid is never scored.

Checked against the CPU backend, with identical hits and scores:

| Test | Hits |
|---|---|
| MSV000094551 / 4e5f76eb… (GNPS2 FBMN) | 33,610 |
| MSV000084030 / 256ba734… (GNPS1 FBMN) | 1,684 |
| Same, with no precursor filter and `--n-max-peaks 16` to force the CPU fallback | 78,784 |

On tasks this small, the run time is spent reading the mzML files and compiling
the kernel, so the GPU is not faster. It pays off once there are millions of
candidate pairs, for example with no precursor filter or with large datasets.

SimMS is only used by `find_similar_spectrum.py`: `batch_similar_spectra.py`
scores with matchms on the CPU.

### Install

```bash
uv sync
```

`pyproject.toml` declares `torch`, `sparsestack`, `numba-cuda[cu13]` and `simms`
(git, pinned to commit `d36f007`). Three details:

- SimMS declares Python < 3.13, but this venv runs 3.13. A
  `[[tool.uv.dependency-metadata]]` entry relaxes that bound so uv can resolve
  it.
- The project now requires Python ≥ 3.10. On 3.9, SimMS needs matchms ≥ 0.24,
  which conflicts there with `pyteomics>=5.0`.
- `numba-cuda` is required: SimMS' kernels fail to compile with the CUDA target
  bundled in numba 0.67 (`Signature mismatch: 2 argument types given, but
  function takes 1 arguments`).

## Why match rates differ

### Share of queries matched, per task/dataset pair

For each of the 554 pairs done on 2026-11-09, the share of query spectra with
at least one hit (`n_matched_queries / n_query_spectra` in
`similarity_results/summary.csv`). Over all pairs the median is 33.3% (25th–75th
percentile: 8.0–76.8%), and 2,376,514 of 7,979,575 queries matched (29.8%).

The pairs split by workflow. The GNPS version is read from
`job_parameters.yaml`, because `nf_to_proteosafe.py` also gives GNPS2 jobs a
`params.xml`. MS-Cluster is `RUN_MSCLUSTER` in `params.xml`.

| Workflow | Pairs | Median | 25th–75th pct | Queries matched |
|---|---:|---:|---:|---:|
| FBMN, GNPS1 | 181 | 81.9% | 22.1–97.1% | 852,500 / 1,283,319 (66.4%) |
| Classical MN, GNPS1, MS-Cluster off | 30 | 46.6% | 3.4–94.9% | 76,830 / 123,644 (62.1%) |
| METABOLOMICS-SNETS-MZMINE, GNPS1 | 14 | 38.4% | 16.0–63.8% | 42,264 / 149,360 (28.3%) |
| Classical MN, GNPS1, MS-Cluster on | 208 | 33.4% | 14.7–64.0% | 941,721 / 3,315,266 (28.4%) |
| FBMN, GNPS2 | 86 | 7.8% | 4.4–48.2% | 245,614 / 901,053 (27.3%) |
| Classical MN, GNPS2 | 35 | 6.2% | 2.0–12.6% | 217,585 / 2,206,933 (9.9%) |

Number of pairs per range of the share of queries matched:

| Workflow | 0% | 0–10% | 10–30% | 30–50% | 50–70% | 70–90% | 90–99% | 99–100% |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| FBMN, GNPS1 | 15 | 20 | 17 | 9 | 19 | 22 | 53 | 26 |
| Classical MN, GNPS1, MS-Cluster off | 2 | 8 | 2 | 3 | 2 | 2 | 6 | 5 |
| METABOLOMICS-SNETS-MZMINE, GNPS1 | 1 | 2 | 4 | 1 | 4 | 1 | 1 | 0 |
| Classical MN, GNPS1, MS-Cluster on | 12 | 24 | 60 | 32 | 43 | 37 | 0 | 0 |
| FBMN, GNPS2 | 0 | 49 | 15 | 0 | 4 | 7 | 8 | 3 |
| Classical MN, GNPS2 | 4 | 16 | 14 | 1 | 0 | 0 | 0 | 0 |
| **All** | 34 | 119 | 112 | 46 | 72 | 69 | 68 | 34 |

- **Most pairs above 90% are FBMN GNPS1 tasks.** Of the 102 pairs at 90% or
  more, 79 are FBMN GNPS1 tasks, 11 are FBMN GNPS2 tasks, 11 are classical tasks
  with MS-Cluster off, and 1 is a METABOLOMICS-SNETS-MZMINE task. In all of
  these, each query spectrum is one raw scan rather than a consensus, so the
  scan itself can be found in the dataset.
- **MS-Cluster on caps the rate below 90%.** None of its 208 pairs reaches 90%.
  With MS-Cluster on, a query is a consensus of several scans. It reaches 0.9
  against one of them only when those scans were nearly identical.
- **GNPS2 tasks match least.** The medians are 7.8% (FBMN) and 6.2% (classical).
  This is the pooled-file effect described below: the cited MSV holds only part
  of the files the task used. Counting each task once, across all its datasets,
  raises these rates (next section).
- **Pairs at 0%** (34) are found in almost every group. The task did not use that
  dataset's files, or the queries and the raw scans were filtered differently.
- **Some pairs are tiny.** Three tasks on MSV000082614 hold a single query
  spectrum each, and each reaches 100%.

### Share of queries matched, per task

A task that pools files from several MassIVE datasets is scored once per
dataset, and each pair only finds the queries whose source files are in that
dataset. The per-pair rate above therefore understates these tasks. Counting a
query as matched when it has a hit in *any* of the task's datasets gives the
per-task rate.

Task `e4a5b96dddfd4ccb8f7ab54095684e10` (GNPS2 classical networking, PMID
41331045, "1Kstrains_full_metadata_blanks_MCS2_without_propagatedlib") is the
clearest case. Its `flow_filelinking.yaml` lists 4,020 input files from 15
MassIVE datasets (`input_spectra/MSV000088764_PLT2_H8.mzML`, …), 194 to 572
files each. Each of its 15 pairs matches 0.9–16.8% of the 105,203 queries.
Taken together, 79,113 queries (75.2%) match in at least one dataset.

The 554 pairs come from 402 tasks, and 62 tasks were scored against more than
one dataset. Per task, the median rate is 63.6% (25th–75th percentile:
22.8–91.3%), and 2,050,365 of 3,955,453 queries matched (51.8%). A task's
queries are counted once here, whereas the per-pair totals count them once
per dataset.

| Workflow | Tasks | Several datasets | Median | 25th–75th pct | Queries matched |
|---|---:|---:|---:|---:|---:|
| FBMN, GNPS1 | 162 | 15 | 86.8% | 49.6–97.5% | 845,768 / 1,158,286 (73.0%) |
| Classical MN, GNPS1, MS-Cluster off | 25 | 2 | 67.6% | 9.3–97.0% | 75,376 / 118,105 (63.8%) |
| METABOLOMICS-SNETS-MZMINE, GNPS1 | 10 | 1 | 61.5% | 48.7–67.8% | 40,043 / 76,312 (52.5%) |
| Classical MN, GNPS1, MS-Cluster on | 147 | 29 | 57.5% | 30.7–71.1% | 768,140 / 1,733,537 (44.3%) |
| FBMN, GNPS2 | 47 | 11 | 22.6% | 9.7–88.8% | 228,922 / 530,740 (43.1%) |
| Classical MN, GNPS2 | 11 | 4 | 6.2% | 0.0–12.8% | 92,116 / 338,473 (27.2%) |

Number of tasks per range of the share of queries matched:

| Workflow | 0% | 0–10% | 10–30% | 30–50% | 50–70% | 70–90% | 90–99% | 99–100% |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| FBMN, GNPS1 | 6 | 16 | 13 | 7 | 19 | 22 | 53 | 26 |
| Classical MN, GNPS1, MS-Cluster off | 0 | 7 | 1 | 3 | 2 | 0 | 7 | 5 |
| METABOLOMICS-SNETS-MZMINE, GNPS1 | 1 | 0 | 1 | 1 | 5 | 1 | 1 | 0 |
| Classical MN, GNPS1, MS-Cluster on | 6 | 8 | 22 | 30 | 41 | 40 | 0 | 0 |
| FBMN, GNPS2 | 0 | 13 | 13 | 0 | 3 | 6 | 9 | 3 |
| Classical MN, GNPS2 | 2 | 4 | 3 | 1 | 0 | 1 | 0 | 0 |
| **All** | 15 | 48 | 53 | 42 | 70 | 70 | 70 | 34 |

- **Several datasets raise the rate the most.** For the 62 tasks scored against
  more than one dataset, the median per-task rate is 35.8%, against 27.8% for
  their best single pair and 17.1% for their median pair. The two tasks with 14
  and 15 datasets on GNPS1 (`cb82ed06…`, `0ea63247…`, MS-Cluster on) reach
  79.9% and 81.2%, while none of their pairs passes 34.7%.
- **MS-Cluster on gains the most.** Its median rises from 33.4% per pair to
  57.5% per task, because 29 of its 147 tasks span several datasets. It still
  has no task at 90% or more.
- **GNPS2 tasks stay low.** Even counted per task, the medians are 22.6% (FBMN)
  and 6.2% (classical), so pooling across datasets does not explain all of the
  gap. Where these files came from is not checked yet. Only `e4a5b96d…` names
  its files after their MassIVE datasets. The other classical GNPS2 tasks list
  562 input files in `flow_filelinking.yaml`, none with a dataset prefix, and
  the FBMN GNPS2 tasks do not list theirs there.

### FBMN (cosine), by GNPS version and peak filters

| Source | Filters | Tasks | Query spectra | Matched | Match rate |
|---|---|---:|---:|---:|---:|
| GNPS1 | On | 99 | 690,834 | 499,569 | 72.3% |
| GNPS1 | Off | 21 | 189,664 | 122,653 | 64.7% |
| GNPS2 | Off (yes/no flags) | 18 | 199,729 | 87,469 | 43.8% |
| GNPS2 | On | 7 | 72,879 | 17,146 | 23.5% |

**GNPS1 tasks match far better than GNPS2 tasks.** The cause is the input
files, not the scoring. GNPS2 tasks are often reanalyses that pool many files,
up to 1,889 in one task. Those files come from user uploads or from several
datasets, so the MSV the paper cites holds only part of them, or none. A query
whose source file is not in the cited MSV cannot be found there, however good
the matching.

**"Off (yes/no flags)".** GNPS2 passes `job_parameters.yaml` to
`filter_spectra.py` unchanged, and that script only filters when the value is
`"1"`. A `precursor_filter` of `yes` or `no` therefore switches the filters
off, whichever was meant. These tasks are reproduced without filters.

**Filters on vs off (GNPS1).** With the filters on, queries and raw scans both
keep only their dominant peaks (6 per 50 Da, none near the precursor). That
likely makes the cosine less sensitive to the small, low-intensity differences
between an exported FBMN spectrum and its raw scan, so more pairs pass 0.9.
The GNPS2 "On" group is small (7 tasks) and is dominated by the pooled-file
effect above, so its lower rate says little about the filters.

### Classical MN (SPLASH), GNPS1 tasks by MS-Cluster setting

These figures come from the SPLASH runs made before classical tasks moved to
cosine. SPLASH has since been removed from `batch_similar_spectra.py`.

| MS-Cluster | Tasks | Tasks with matches |
|---|---:|---:|
| Off | 18 | 9 |
| On | 118 | 0 |

Classical MN tasks are matched by exact SPLASH hash, which only finds
identical peak lists. With MS-Cluster on (`RUN_MSCLUSTER`), each exported
spectrum is a merged consensus of several scans, so no raw scan can hash
identically. Only tasks with MS-Cluster off can match at all. The 3 GNPS2
classical tasks matched nothing either.

Most SPLASH matches come from two datasets: MSV000086107 (11,178 of 38,495
queries) and MSV000082402 (4,589 of 5,346). MSV000083134 matched all 863 of its
queries.
