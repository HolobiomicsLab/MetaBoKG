# data_retriever

Collects the papers that cite GNPS or FBMN, the GNPS jobs they mention, and the
MetaboLights and Metabolomics Workbench studies listed in ReDU. `mapping/` and
`metadata_recon/` read the results.

## Workflow

```text
iCite + PubMed + PMC
        │  pmid.py
        ▼
papers_summary.csv   (one row per paper)
        │  find_massive_gnps.py
        ▼
papers_summary.csv   (adds task IDs, methods and MassIVE accessions)
        │  job_download.py, nf_to_proteosafe.py
        ▼
downloaded MN/FBMN jobs
        │  link_massive_gnps_llm.py
        ▼
job_massive_llm.csv
```

Run from the repository root:

| Step | Command | What it does |
|---|---|---|
| 1 | `python data_retriever/pmid.py` | Finds the citing papers and downloads open-access full text from PMC |
| 2 | `python -m data_retriever.find_massive_gnps` | Converts papers to markdown, finds GNPS task IDs and MassIVE accessions |
| 3 | `python data_retriever/job_download.py` | Downloads the molecular networking (MN and FBMN) jobs |
| 3b | `python data_retriever/nf_to_proteosafe.py` | Adds the ProteoSAFe (GNPS1) file layout to GNPS2 Nextflow FBMN and classical networking jobs |
| 4 | `python data_retriever/link_massive_gnps_llm.py` | Links each downloaded task to its MassIVE dataset with an LLM (needs `OPENAI_API_KEY`) |

Steps 1 to 3 are also the `fetch`, `extract` and `jobs` stages of `main.py`.

## Scripts

| File | Role |
|---|---|
| `pmid.py` | Gets papers citing `SOURCE_PMIDS` (GNPS 27504778, FBMN 32839597) from iCite and metadata from PubMed, then downloads open-access full text from PMC (PDF, else TXT or XML). A paper with a `PMID<id>_*` file already present is not downloaded again. |
| `find_massive_gnps.py` | Converts PDFs with docling to markdown, finds task IDs and MassIVE accessions, and updates `papers_summary.csv`. |
| `hex_finder.py` | The GNPS task ID detectors used by `find_massive_gnps.py`. |
| `job_download.py` | Finds the server (GNPS1 or GNPS2) and workflow of each task, records it in a local status table, and downloads only the MN and FBMN jobs. Tasks already downloaded or marked broken are skipped. Supports `--gnps-version 1\|2\|auto`, `--tasks`, `--tasks-file`, `--dry-run`, `--force`. |
| `nf_to_proteosafe.py` | Writes ProteoSAFe files (`params.xml`, annotation `.tsv`, `clusterinfo_summary/`, `quantification_table_reformatted/`, `clusterinfo/`, `.mgf`, …) next to `nf_output/` in each GNPS2 FBMN or classical networking job, so the readers of GNPS1 jobs process them too. Fixes decimal commas and drops MS-DIAL alignment columns. A job with a `params.xml` is skipped unless `--rewrite`. |
| `link_massive_gnps_llm.py` | Reads `papers_summary.csv` and converted markdown, and writes `job_massive_llm.csv`. Only tasks marked as downloaded are linked. `--resume` keeps the earlier answers and only sends new tasks to the LLM. |
| `mm_papers.py` | Lists the papers linked to MetaboLights and Metabolomics Workbench studies, resolves DOIs to PMIDs through PubMed, downloads available full text from PMC, converts papers with docling, and writes a summary table. Run with `python -m data_retriever.mm_papers` (`--skip-download`, `--skip-convert`). |

## Data

Downloaded papers, job files, study metadata and intermediate tables are local
working data and are not tracked in the repository. Two CSV tables are tracked:

| Path | Content |
|---|---|
| `papers_summary.csv` | The paper table. See below. |
| `job_massive_llm.csv` | One row per downloaded task: `pmid`, `filename`, `task_id`, `massive_ids`, `reason`. Read by `metadata_recon/`. |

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
`python pmid.py --licenses-only`; results are cached locally.

`gnps_jobs_downloaded_workflow_view` is left over from an earlier version of
`job_download.py` that also downloaded other workflows. Nothing reads it now.
The local job status table records whether a job is on disk.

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
2. Already-downloaded job folders are added without a lookup, reading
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
`https://gnps2.org/status?task=<task_id>`, then extracted into the local job
directory.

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

### Job status tracking

The local status table keeps:

| Column | Content |
|---|---|
| `task_id` | GNPS task ID |
| `gnps_version` | `1`, `2`, or empty if no server knows the task |
| `workflow` | Workflow name given by the server |
| `is_network` | `yes` if the workflow is in `NETWORK_WORKFLOWS`. Recomputed on every run, so editing the list applies to old rows. |
| `downloaded` | `yes` if the job is present locally |
| `broken` | `yes` if GNPS returns an unusable archive (empty `params.xml`). These jobs are never fetched again. |
| `checked_at` | Time of the lookup |

Delete a row to have its task looked up again.

## MetaboLights and Metabolomics Workbench papers

`mm_papers.py` collects the papers linked to the MetaboLights and Metabolomics
Workbench studies, separately from the GNPS papers above.

```text
study metadata
        │  mm_papers.py
        ▼
downloaded papers  ──────►  summary table
        │  mm_papers.py converts new papers
        ▼
converted markdown
```

Run from the repository root:

| Step | Command | What it does |
|---|---|---|
| 1 | `python -m data_retriever.mm_papers` | Lists the papers, downloads available full text from PMC and converts them to markdown |
| 2 | `python -m data_retriever.mm_papers --skip-download` | Converts papers downloaded since the previous run |

Downloaded and converted papers are not processed again, so the command can be
rerun. The downloaded papers, markdown conversions and summary table are local
outputs and are not stored in the repository.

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
