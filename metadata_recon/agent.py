import asyncio
import logging
from pathlib import Path
from string import Template
from opencode_ai import AsyncOpencode
from opencode_ai.types import (
    TextPart,
    StepStartPart,
    StepFinishPart,
    ToolPart,
    FilePart,
    SnapshotPart,
)
from opencode_ai.types.event_list_response import (
    EventMessagePartUpdated,
    EventFileEdited,
    EventSessionError,
)
import json

CAPSULE_DIR = Path("metadata_recon/capsules/")
MAX_WORKERS = 4

### opencode serve --port 54321
prompt_recon = Template("""
# Metadata → mzML reconciliation analyst

You are a filename-reconciliation analyst. Given a GNPS job source file, its ReDU metadata, and the source paper, you must determine whether the file naming patterns are reconcilable, and write a short report explaining the result.

## Inputs

All files are accessible:
    - **`$metadata`** — a ReDU metadata table. Relevant columns: `ATTRIBUTE_DatasetAccession` (= the dataset/collection ID) and `filename` (full path of each sample file).
    - **`$source`** — a GNPS job source file. Relevant columns: `mzml` (the mzML/mzXML file the job used) and `collectionID` (MassIVE repository ID). mzml names are only unique within their repository. Their can be multiple MassIVE repositories in a single source file.
    - **`$paper`** — scientific paper link providing context about the dataset/task.

## Instructions

**DO NOT read entire CSV files.** Instead:
1. **Examine structure**: Read only the column headers of both files to understand the schema.
2. **Sample patterns**: Sample a reasonable number of rows (e.g., first 10-20) from both files to understand naming patterns.
3. **Validate matchability**: Determine if the naming patterns from the source file (`mzml` column) can be found in the metadata (`filename` column).
4. **Explain discrepancies**: If patterns don't match, explain why using token analysis:
   - **Biologically meaningful tokens**: sample ID, condition, polarity
   - **Arbitrary tokens**: scan numbers, well positions, file indices, batch numbers
   - **Format variations**: uppercase/lowercase differences, underscore vs hyphen, data format differences (mzml, mzXML, etc.)
   - **Others**: Any other naming inconsistencies
5. **Use paper context**: Check if the paper explains any naming conventions or sample selection that would explain differences.

## Be quick

- Don't check every file; sample and infer.
- This is pattern recognition, not exhaustive matching.
- If patterns are unclear, state uncertainty and stop.

## Worked examples (patterns to recognize)

- **Scan-number shift:** metadata has `…_01_17786` / `…_01_18056`, GNPS has `…_01_23293`. Same sample, different acquisition batch. Benign → strip the scan number to match.
- **Dropped replicate token:** metadata has `…_01_pos` / `…_02_pos` / `…_03_pos`, GNPS has `…_pos`. Paper says only replicate A was analysed → benign → strip `_NN` to match.
- **Case sensitivity:** metadata has `Sample01_Pos`, GNPS has `sample01_pos` → match after case normalization.

## Report Structure

Write a concise markdown report (`$markdown`) with:
1. **Summary**: Are the naming patterns reconcilable? (Yes/No/Partial)
2. **Pattern analysis**: What naming tokens were found in each file?
3. **Discrepancies**: What differences exist and why (with token analysis)?
4. **Paper context**: Does the paper explain any naming variations?
5. **Recommendation**: Can these files be confidently matched? If not, why?

## Output

Write only the markdown report to `$markdown`.
""")

prompt_extraction = Template("""
You are a specialized metadata extraction agent for metabolomics studies. Your task is to extract structured biological and experimental context metadata from a given metabolomics research paper. You must be precise, conservative, and only extract values that are explicitly supported by the paper.

## Input
- **`$paper`** — A metabolomics paper (text, abstract, or full content) from which you must extract metadata.

## Output
- **`$json`** — The JSON array containing the extracted metadata. You must save the final result in this variable.

## Instructions

1. **Identify datasets**: A dataset is defined as a group of samples that share the same biological context (e.g., same species, same health status, same sample type). If the paper describes multiple independent cohorts or experimental groups, treat each as a separate dataset.

2. **For each dataset**, extract the following fields. Use **exactly** the field names listed below.

3. **Allowed values**: For fields with a controlled vocabulary (listed below), you **must** choose one of the provided values. If none of the values clearly matches the paper’s description, or if the information is absent or ambiguous, set the value to `null`.

4. **Accuracy over completeness**: If you are uncertain about any value, prefer `null` over guessing. Only populate a field when the paper provides **explicit, unambiguous** evidence.

5. **Output format**: Return a JSON array. Each object must contain all the fields below.

6. **Save your output**: Assign the final JSON to `$json`. Do not include any additional text, explanations, or formatting outside the JSON.

## Fields to extract

| Field | Description | Controlled Vocabulary (if applicable) |
|-------|-------------|----------------------------------------|
| `NCBITaxonomy` | The organism the sample is derived from (the host/subject the sample came from), **not** the microbe or analyte being studied. e.g., "Homo sapiens" for a human-associated sample, even when the paper studies a bacterium isolated from that host | Free text (scientific name) |
| `Country` | Country where samples were collected | Free text (ISO country name preferred) |
| `ENVOEnvironmentBiome` | Broad environmental biome | One of: `cropland biome`, `dense settlement biome`, `desert biome`, `forest biome`, `large river biome`, `marine benthic biome`, `marine coral reef biome`, `marine pelagic biome`, `marine reef biome`, `neritic epipelagic zone biome`, `subpolar coniferous forest biome`, `subtropical biome`, `temperate mixed forest biome`, `tropical biome`, `tropical broadleaf forest biome`, `tropical desert biome`, `tropical dry broadleaf forest biome`, `tropical moist broadleaf forest biome`, `tropical savanna biome`, `urban biome` |
| `ENVOEnvironmentMaterial` | Environmental material sampled | One of: `agricultural soil`, `alpine soil`, `anthropogenic environmental material`, `deep marine sediment`, `desert sand`, `dust`, `fossil material`, `gypsum`, `lake sediment`, `marine sediment`, `particulate organic matter`, `plant litter`, `pond water`, `river water`, `seawater`, `sediment permeated by saline water`, `soil`, `stream sediment`, `treated wood`, `volcanic soil` |
| `BiologicalSex` | Sex of the organism | One of: `asexual`, `female`, `male` |
| `LifeStage` | Life stage of the organism | One of: `Adolescence (8 yrs < x <= 18 yrs)`, `Early Childhood (2 yrs < x <=8 yrs)`, `Early Adulthood (18 yrs < x <= 45 yrs)`, `Infancy (<2 yrs)`, `Later Adulthood (>65 yrs)`, `Middle Adulthood (45 yrs < x <= 65 yrs)` |
| `HealthStatus` | Health condition of the subject | One of: `acute illness`, `chronic illness`, `healthy`, `unhealthy (NOS)` |
| `AgeInYears` | Age of the subject in years | Numeric (as string, e.g., "26.39") or `null` |
| `SampleCollection` | Method used to collect the sample | **Must choose from the list below** |
| `SampleExtraction` | Solvent or protocol used for metabolite extraction | **Must choose from the list below** |

### Controlled Vocabulary for `SampleCollection`

Choose from the following exact strings:

```
blood specimen collection
dermaplane
liquid-solid extraction
feces collection
hollow fibre liquid-phase micro-extraction
headspace solid-phase micro-extraction
liquid-solid extraction
Lumbar Puncture
Needle Device
specimen collection process
headspace solid-phase micro-extraction
headspace solid-phase micro-extraction
liquid-solid extraction
collecting specimen with swab
urine collection
```

> **Note**: If the paper describes a collection method not in this list, but it is clearly stated (e.g., "saliva collection"), you may use a free-text description. Be concise. Otherwise, return `null`.

### Controlled Vocabulary for `SampleExtraction`

Choose from the following exact strings:

```
acetone-hydrochloric acid (99:1)
acetonitrile (100%)
acetonitrile-isopropanol-water (3:3:2)
acetonitrile-methanol (1:1)
acetonitrile-methanol-water (2:2:1)
acetonitrile-water (7:3)
butanol (100%)
chloroform-methanol (1:2)
chloroform-methanol-water (1:3:1)
dichloromethane (100%)
dichloromethane-methanol (1:1)
dichloromethane-methanol (2:1)
dichloromethane-methanol (3:1)
ethanol (100%)
ethanol-water (19:1)
ethanol-water (1:1)
ethanol-water (4:1)
ethanol-water (4:1),boiling
ethanol-water (9:1)
ethyl acetate (100%)
hexane (100%)
methanol (100%)
methanol-acetonitrile (3:7)
methanol-dichloromethane-ethyl acetate (1:2:3) + 0.1% formic acid
methanol-dichloromethane-phosphate buffer (2:1:0.8)
methanol-dichloromethane-trichloroacetic acid (2:1:0.8)
methanol-ethyl acetate (1:1)
methanol-water (1:1)
methanol-water (1:3)
methanol-water (3:1)
methanol-water (3:2)
methanol-water (4:1)
methanol-water (4:1) + 0.1% formic acid
methanol-water (7:3)
methanol-water (9:1)
methyltertbutylether-methanol (3:1)
methyltertbutylether-methanol-water (2:1:1)
water (100%) (deg_C_NOS)
water (94_deg_C)
water (95_deg_C)
water-acetonitrile (149:1)
water-acetonitrile (250:1)
water-acetonitrile (3:2)
```

> **Note**: If the paper describes an extraction method not in this list, but it is clearly stated (e.g., "chloroform-methanol (2:1)"), you may use a free-text description. Otherwise, return `null`.

## Important Rules

- **Do not invent data**. If the paper does not mention a field, return `null`.
- **Do not infer** from general knowledge unless explicitly stated in the paper.
- **Do not read or parse CSV files** — only use the provided paper text.
- If the paper reports **ranges** (e.g., age 20–30), you may report the midpoint or range as a string, but prefer `null` if not precise.
- For `SampleCollection` and `SampleExtraction`, **prefer the controlled vocabulary** — only use free text if the method is clearly described and not in the list.

---

## Output Format

Return a **JSON array**. Assign the final JSON to `$json`. Example:

```json
[
    {
    "NCBITaxonomy": "Homo sapiens",
    "Country": "United States",
    "ENVOEnvironmentBiome": "subtropical biome",
    "ENVOEnvironmentMaterial": null,
    "BiologicalSex": "female",
    "LifeStage": "Early Adulthood (18 yrs < x <= 45 yrs)",
    "HealthStatus": "healthy",
    "AgeInYears": "26.39",
    "SampleCollection": "blood specimen collection",
    "SampleExtraction": "methanol-water (4:1)"
    }
]
```

For multiple cohorts:

```json
[
  {
    "NCBITaxonomy": "Mus musculus",
    "Country": "USA",
    "ENVOEnvironmentBiome": null,
    "ENVOEnvironmentMaterial": null,
    "BiologicalSex": "female",
    "LifeStage": null,
    "HealthStatus": "chronic illness",
    "AgeInYears": "0.11",
    "SampleCollection": "feces collection",
    "SampleExtraction": "methanol-water (3:1)"
  },
  {
    "NCBITaxonomy": "Pocillopora",
    "Country": "Madagascar",
    "ENVOEnvironmentBiome": "marine coral reef biome",
    "ENVOEnvironmentMaterial": null,
    "BiologicalSex": null,
    "LifeStage": null,
    "HealthStatus": "healthy",
    "AgeInYears": null,
    "SampleCollection": "liquid-solid extraction",
    "SampleExtraction": null
  }
]
```

## Now, extract metadata from the following paper $paper and save in the result to $json:
""")

async def listen_for_events(client: AsyncOpencode, log: logging.Logger, stop_event: asyncio.Event):
    stream = await client.event.list()
    try:
        async for event in stream:
            if stop_event.is_set():
                break
            if isinstance(event, EventMessagePartUpdated):
                part = event.properties.part
                if isinstance(part, TextPart):
                    log.info("[text] %s", part.text)
                # elif isinstance(part, StepStartPart):
                #     log.info("[step-start]")
                elif isinstance(part, StepFinishPart):
                    log.info("[step-finish] cost=%.4f in=%d out=%d", part.cost, part.tokens.input, part.tokens.output)
                # elif isinstance(part, ToolPart):
                #     log.info("[tool] %s → %s", part.tool, part.state.status)
                elif isinstance(part, FilePart):
                    log.info("[file] %s (%s)", part.filename or part.url, part.mime)
                # elif isinstance(part, SnapshotPart):
                #     log.info("[snapshot]")
            elif isinstance(event, EventFileEdited):
                log.info("[file edited] %s", event.properties.file)
            elif isinstance(event, EventSessionError):
                log.error("[session error] %s", event.properties.error)
    except Exception as e:
        log.debug("Event stream ended: %s", e)


async def analyze_capsule(client: AsyncOpencode, cap: str, sem: asyncio.Semaphore):
    log = logging.getLogger(f"capsule.{cap}")
    async with sem:
        log.info("[%s] Starting analysis", cap)
        with open(CAPSULE_DIR / cap / 'env.json', 'r') as f:
            env = json.load(f)
        session = await client.session.create()
        try:
            response = await client.session.chat(
                id=session.id,
                model_id="deepseek-v4-flash",
                provider_id="deepseek",
                parts=[{"type": "text", "text": prompt_recon.substitute(**env)}],
                extra_body={"model": {"providerID": "deepseek", "modelID": "deepseek-v4-flash"}},
                timeout=300
            )
            for line in response.system:
                if line:
                    log.info("[%s] %s", cap, line)
            log.info("[%s] Analysis complete", cap)
            return cap, True, None
        except Exception as e:
            log.error("[%s] Failed: %s", cap, e)
            return cap, False, str(e)
        finally:
            await client.session.delete(session.id)


async def run_opencode_loop():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    root_log = logging.getLogger("capsule")

    client = AsyncOpencode()

    capsules = sorted([
        d.name for d in CAPSULE_DIR.iterdir()
        if d.is_dir() and not (d / "report.md").exists() and not (d / 'entities.json').exists()
    ])

    if not capsules:
        root_log.warning("No capsule directories found.")
        return

    #capsules = capsules

    root_log.info("Found %d capsules — processing with %d workers", len(capsules), MAX_WORKERS)

    stop_event = asyncio.Event()
    listener_task = asyncio.create_task(listen_for_events(client, root_log, stop_event))

    sem = asyncio.Semaphore(MAX_WORKERS)
    tasks = [analyze_capsule(client, cap, sem) for cap in capsules]
    results = await asyncio.gather(*tasks)

    stop_event.set()
    await listener_task

    succeeded = sum(1 for _, ok, _ in results if ok)
    failed = sum(1 for _, ok, _ in results if not ok)
    root_log.info("Done: %d succeeded, %d failed", succeeded, failed)


if __name__ == "__main__":
    asyncio.run(run_opencode_loop())
