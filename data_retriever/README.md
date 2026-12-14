# data_retriever

Collects the papers that cite GNPS or FBMN, the GNPS jobs they mention, and the
MetaboLights and Metabolomics Workbench studies listed in ReDU. `mapping/` and
`metadata_recon/` read the results.

## Workflow

```text
iCite + PubMed + PMC
        │  pmid.py
        ▼
papers/  ───────────────►  papers_summary.csv   (one row per paper)
        │  find_massive_gnps.py        ▲
        ▼                              │ adds task IDs, accessions, job status
papers_md/  ───────────────────────────┤
        │                              │
        │  link_massive_gnps_llm.py    │ job_download.py
        ▼                              ▼
job_massive_llm.csv                gnps_jobs/<pmid>/<task_id>/

test/data/redu_metadata.tsv
        │  download_studies.py
        ▼
mtbls_study/, mw_study/, download_summary.csv
```

Run from the repository root:

| Step | Command | What it does |
|---|---|---|
| 1 | `python data_retriever/pmid.py` | Finds the citing papers and downloads the new ones |
| 2 | `python -m data_retriever.find_massive_gnps` | Converts papers to markdown, finds GNPS task IDs and MassIVE accessions |
| 3 | `python data_retriever/job_download.py` | Downloads the molecular networking (MN and FBMN) jobs in `gnps_task_ids` (see [GNPS job filtering](#gnps-job-filtering)) |
| 3b | `python data_retriever/nf_to_proteosafe.py` | Adds the ProteoSAFe (GNPS1) file layout to the GNPS2 Nextflow FBMN and classical networking jobs |
| 4 | `python data_retriever/link_massive_gnps_llm.py` | Links each downloaded task to its MassIVE dataset with an LLM (needs `OPENAI_API_KEY`) |
| 5 | `python -m data_retriever.download_studies --tsv test/data/redu_metadata.tsv` | Downloads the ReDU MTBLS and MW studies |

Steps 1 to 3 are also the `fetch`, `extract` and `jobs` stages of `main.py`.
Step 5 doesn't depend on the others. Rerun it when `redu_metadata.tsv` changes.

## Scripts

| File | Role |
|---|---|
| `pmid.py` | Gets papers citing `SOURCE_PMIDS` (GNPS 27504778, FBMN 32839597) from iCite and metadata from PubMed, then downloads open-access full text from PMC (PDF, else TXT or XML). A paper with a `PMID<id>_*` file in `papers/` is not downloaded again. |
| `find_massive_gnps.py` | Converts PDFs with docling into `papers_md/`, finds task IDs and MassIVE accessions, and updates `papers_summary.csv`. |
| `hex_finder.py` | The GNPS task ID detectors used by `find_massive_gnps.py`. |
| `job_download.py` | Finds the server (GNPS1 or GNPS2) and workflow of each task, records it in `gnps_jobs_checked.csv`, and downloads only the MN and FBMN jobs. Tasks already downloaded or marked broken are skipped. `--gnps-version 1\|2\|auto`, `--tasks`, `--tasks-file`, `--dry-run`, `--force`. |
| `nf_to_proteosafe.py` | Writes ProteoSAFe files (`params.xml`, annotation `.tsv`, `clusterinfo_summary/`, `quantification_table_reformatted/`, `clusterinfo/`, `.mgf`, …) next to `nf_output/` in each GNPS2 FBMN or classical networking job, so the readers of GNPS1 jobs process them too. Fixes decimal commas and drops MS-DIAL alignment columns. A job with a `params.xml` is skipped unless `--rewrite`. |
| `link_massive_gnps_llm.py` | Reads `papers_summary.csv` and `papers_md/`, and writes `job_massive_llm.csv`. Only tasks with `downloaded` = `yes` in `gnps_jobs_checked.csv` are linked. `--resume` keeps the earlier answers and only sends the new tasks to the LLM. |
| `fix_json_failures.py` | One-off fix for three papers in `job_massive_llm.csv` whose LLM answer was cut off, using links derived by hand. |
| `download_studies.py` | Downloads the studies in `redu_metadata.tsv`. A study with an existing folder is skipped. |
| `mm_papers.py` | Lists the papers of the MetaboLights and Metabolomics Workbench studies (PMIDs and DOIs; DOIs are resolved to PMIDs through PubMed), downloads them from PMC into `MM_papers/`, converts them with docling into `MM_papers_md/` and writes `MM_papers_summary.csv`. Run with `python -m data_retriever.mm_papers` (`--skip-download`, `--skip-convert`). |
| `collect_gnps_unique.py` | Writes `gnps_unique_values.csv`: the distinct `Instrument`, `Adduct` and `LibraryQualityString` values in the GNPS annotation files, plus any unexpected columns. |
| `plot_generation.py` | Plots paper and job statistics (`merged_metrics.png`). |
| `remove_gnps_unwanted_folders.sh` | Removes large unused folders from downloaded jobs, such as network graphs and `qiime2_output`. |

## Data

| Path | Content |
|---|---|
| `papers_summary.csv` | The only paper table. See below. |
| `job_massive_llm.csv` | One row per downloaded task: `pmid`, `filename`, `task_id`, `massive_ids`, `reason`. Read by `metadata_recon/`. |
| `gnps_jobs_checked.csv` | One row per GNPS task already looked up. See [GNPS job filtering](#gnps-job-filtering). |
| `download_summary.csv` | Download status of each ReDU study, rewritten by `download_studies.py`. |
| `gnps_unique_values.csv` | Output of `collect_gnps_unique.py`. |
| `papers/`, `papers_md/` | Full text and its markdown conversion. |
| `gnps_jobs/` | MN and FBMN job results, as `<pmid>/<task_id>/`. |
| `mtbls_study/`, `mw_study/` | Study metadata from MetaboLights and Metabolomics Workbench. |

### `papers_summary.csv`

Each stage updates its own columns, and `pmid.py` keeps the others between runs.
Lists are separated by ` | `.

| Columns | Written by |
|---|---|
| `pmid`, `title`, `authors`, `journal`, `year`, `doi`, `pmcid`, `abstract` | `pmid.py` |
| `downloaded`, `filename` | `pmid.py` |
| `PMID_cited`: which of the source papers it cites | `pmid.py` |
| `license`: normalized id (`cc0`, `cc-by`, `cc-by-nc-nd`, `tdm`, `unknown`, …), `license_raw`: string/URL as reported, `license_url`, `license_source` (`pmc_s3`, `europepmc`, `crossref`, `openalex`), `oa_status` (`open`, `tdm`, `unknown`) | `pmid.py` |
| `converted`, `gnps_task_ids`, `gnps_methods`, `MASSIVE` | `find_massive_gnps.py` |
| `gnps_jobs_downloaded_*`, `gnps_2_jobs_downloaded`: one status per task | `job_download.py` |

The table includes papers that couldn't be downloaded (`downloaded` = `no`), so
filter on that column when you only want those with full text.

Licenses are resolved from PMC (S3 metadata / Europe PMC) for articles with a
`pmcid` and from Crossref / OpenAlex for DOI-only rows. To (back)fill them
without re-fetching metadata or downloading, run
`python pmid.py --licenses-only`; results are cached in `.license_cache.json`.

`gnps_jobs_downloaded_workflow_view` is left over from an earlier version of
`job_download.py` that also downloaded other workflows. Nothing reads it now.
Use `gnps_jobs_checked.csv` to know whether a job is on disk.

## GNPS job filtering

Papers cite many kinds of GNPS tasks: molecular networking jobs, but also
MassIVE dataset submissions, library searches, MolNetEnhancer, Dereplicator,
MassQL, and others. Only molecular networking jobs are kept, because they are
the ones `mapping/` and `nf_to_proteosafe.py` can read.

| Server | Workflows kept |
|---|---|
| GNPS1 (gnps.ucsd.edu, ProteoSAFe) | `METABOLOMICS-SNETS`, `METABOLOMICS-SNETS-V2`, `METABOLOMICS-SNETS-MZMINE`, `METABOLOMICS-SNETS-ANNOTATED-PAIRS`, `FEATURE-BASED-MOLECULAR-NETWORKING` |
| GNPS2 (gnps2.org, Nextflow) | `classical_networking_workflow`, `feature_based_molecular_networking_workflow` |

The list is `NETWORK_WORKFLOWS` in `job_download.py`.

### How `job_download.py` decides

1. Each task ID is looked up once. GNPS1 gives the workflow in
   `status_json.jsp`. GNPS2 gives it as `workflowname` in the task's
   `job_parameters.yaml`. A task neither server knows is recorded with an empty
   `gnps_version`.
2. Job folders already in `gnps_jobs/` are added without a lookup, reading
   `job_parameters.yaml` (GNPS2) or `params.xml` (GNPS1) in the folder. A
   folder with an empty `params.xml` is a broken download and is not counted.
3. Only MN and FBMN jobs that aren't downloaded or broken are fetched:
   - GNPS1: `DownloadResult` with the `download_clustered_spectra` view, else
     `view_all_annotations_DB`. For `METABOLOMICS-SNETS-MZMINE` the first view
     fails, so the archive has no spectra (see
     [Downloading one task file](#downloading-one-task-file)).
   - GNPS2: `/taskzip` returns a tar. gnps2.org builds it on demand and answers
     HTTP 202 until it is ready, so the script retries every 30 s for up to
     30 min. Symlinks to paths on the GNPS2 server are dropped on extraction.

Large GNPS2 tars can also be downloaded by hand from
`https://gnps2.org/status?task=<task_id>`, then extracted into
`gnps_jobs/<pmid>/<task_id>/`.

### Downloading one task file

Any file of a GNPS1 task can be downloaded on its own with `DownloadResultFile`,
whose `file` is the path inside the task. It is the path a USI gives after
`TASK-<task_id>-`: `mzspec:MassIVE:TASK-<task_id>-spectra/specs_ms.mgf:scan:2441`
points at one scan of `spectra/specs_ms.mgf`, and this URL returns the whole
file:

```text
https://gnps.ucsd.edu/ProteoSAFe/DownloadResultFile?task=<task_id>&file=spectra/specs_ms.mgf
```

`massive.ucsd.edu/ProteoSAFe/DownloadResultFile` returns the same file.
`job_download.py` doesn't do this yet. The 11 `METABOLOMICS-SNETS-MZMINE`
jobs got their `spectra/specs_ms.mgf` this way, by hand, on 2026-11-09. That
MGF is the unfiltered MZmine input, not the `main_specnets` output, so
`spectral_matching/` filters it before matching.

### `gnps_jobs_checked.csv`

| Column | Content |
|---|---|
| `task_id` | GNPS task ID |
| `gnps_version` | `1`, `2`, or empty if no server knows the task |
| `workflow` | Workflow name given by the server |
| `is_network` | `yes` if the workflow is in `NETWORK_WORKFLOWS`. Recomputed on every run, so editing the list applies to old rows. |
| `downloaded` | `yes` if the job is in `gnps_jobs/` |
| `broken` | `yes` if GNPS returns an unusable archive (empty `params.xml`). These jobs are never fetched again. |
| `checked_at` | Time of the lookup |

Delete a row to have its task looked up again.

### Cleanup of 2026-11-09

- 137 job folders whose workflow isn't MN or FBMN were removed from
  `gnps_jobs/` (library search, MolNetEnhancer, single-spectrum search,
  Dereplicator, CMMC enrichment, MassQL, …). They are `downloaded` = `no` in
  `gnps_jobs_checked.csv`. Their `papers_summary.csv` statuses were not
  changed.
- 7 GNPS1 MN jobs with an empty `params.xml` are marked `broken` and
  `downloaded` = `no`, in both CSVs. Their folders are still in `gnps_jobs/`.
- `job_massive_llm.csv` was filtered to the downloaded tasks (865 to 542
  rows).

## MetaboLights and Metabolomics Workbench papers

`mm_papers.py` collects the papers linked to the studies in `mtbls_study/` and
`mw_study/`, separately from the GNPS papers above.

```text
mtbls_study/, mw_study/
        │  mm_papers.py          (MetaBoKG .venv)
        ▼
MM_papers/  ──────────────►  MM_papers_summary.csv
        ▲  scihub_download.py   (SciDownl .venv)
        │
        │  mm_papers.py          converts the new papers
        ▼
MM_papers_md/
```

Run from the repository root, except the Sci-Hub step:

| Step | Command | What it does |
|---|---|---|
| 1 | `python -m data_retriever.mm_papers` | Lists the papers, downloads them from PMC and converts them to markdown |
| 2 | `cd data_retriever && /home/matthieu/Documents/ICN/SciDownl/.venv/bin/python scihub_download.py "" https://sci-hub.mk --papers-dir MM_papers --csv MM_papers_summary.csv --failures-csv MM_scihub_failures.csv` | Downloads the papers PMC doesn't have |
| 3 | `python -m data_retriever.mm_papers` | Converts the papers step 2 downloaded |

`scihub_download.py` needs the SciDownl environment, because the MetaBoKG
`.venv` doesn't have scidownl's dependencies. Docling is only in the MetaBoKG
`.venv`. `sci-hub.ru` rejects the captcha, while `sci-hub.mk` worked
(2026-11-10).

### Where the references come from

- **MetaboLights**: the `Study PubMed ID` and `Study Publication DOI` rows of
  `i_Investigation.txt`, paired by position (one column per publication).
- **Metabolomics Workbench**: PMIDs and DOIs in the `PUBLICATIONS` fields of
  the study JSON. The JSON is read as text, because many files are not valid
  JSON. `PROJECT.DOI` is ignored: it is the DOI of the dataset (`10.21228/…`),
  not of a paper. A `PUBLICATIONS` field that gives only a title is not looked
  up.
- Placeholder DOIs (`10.0000/…`) are dropped.
- A DOI without a PMID is looked up in PubMed (`esearch` on `[DOI]`). The
  match is kept only if the DOI of the returned record is the same.

### Files

| Path | Content |
|---|---|
| `MM_papers_summary.csv` | One row per paper: `pmid`, `title`, `authors`, `journal`, `year`, `doi`, `pmcid`, `abstract`, `downloaded`, `filename`, `converted`, `studies` (study IDs citing it, ` \| ` separated), `sources` (`MetaboLights`, `MetabolomicsWorkbench`). Papers PubMed doesn't have are kept with their DOI only. |
| `MM_papers/` | `PMID<pmid>_<title>.<pdf\|txt\|xml>`, or `DOI<doi>_<title>.pdf` for a Sci-Hub paper without a PMID |
| `MM_papers_md/` | Markdown of each paper, same file name with `.md` |
| `MM_papers_md/.failed` | PDFs that crashed docling. They are skipped. Delete a line to try a file again. |
| `MM_papers_md/.converting` | The PDF being converted. If a run crashes, the next run moves it to `.failed`. |
| `MM_scihub_failures.csv` | Papers Sci-Hub couldn't download (`pmid`, `doi`, `error`) |

Downloaded and converted papers are not processed again, so the steps can be
rerun.

### First run (2026-11-10)

- 1,374 of 3,123 MetaboLights studies and 91 of 2,965 Workbench studies
  reference a paper: 1,368 distinct papers.
- A PMID was found for 260 of the 444 DOIs that had none. Most of the others
  are preprints (bioRxiv, Research Square) or journals PubMed doesn't index.
- PMC: 883 papers downloaded. 882 were converted; one PDF
  (`PMID35039477_…`) crashes docling with a segfault.
- Sci-Hub: 189 of the 485 remaining papers downloaded (32 of them without a
  PMID), so 1,072 papers in `MM_papers/`. The 296 failures are almost all
  papers Sci-Hub doesn't have ("No pdf tag was found").
- Markdown: 1,071 of the 1,072 papers converted (all but `PMID35039477_…`).
