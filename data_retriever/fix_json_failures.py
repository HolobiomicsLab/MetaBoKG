"""
One-shot fix for the JSON-parse-failed rows in job_massive_llm.csv.

The LLM truncated its JSON output (hit max_tokens) on three papers, so the
linker wrote error rows with empty massive_ids/reason. We manually re-derived
the task-id → MASSIVE mapping from the methods/data-availability paragraphs
of those three papers and apply it here.

Run once, in place:
    python data_retriever/fix_json_failures.py
"""

from __future__ import annotations

import csv
from pathlib import Path

HERE = Path(__file__).parent
CSV_PATH = HERE / "job_massive_llm.csv"

PIPE_SEP = " | "

# (pmid, task_id) -> (massive_ids list, reason)
CORRECTIONS: dict[tuple[str, str], tuple[list[str], str]] = {

    # -------------------------------------------------------------------
    # PMID 32766448 — Mapping of host-parasite-microbiome interactions
    # (Chagas disease). Data-availability paragraph lists every task with
    # its purpose; positive/negative-mode networking and FBMN jobs draw
    # on all positive/negative tissue datasets respectively, and each
    # carnitine-treatment tissue is paired with one MSV.
    # -------------------------------------------------------------------
    ("32766448", "801f2cc53c504fad8e64a08565173309"): (
        ["MSV000082614", "MSV000082618", "MSV000082612", "MSV000082616"],
        "Methods describe this task as the positive-mode classical molecular networking from mzXML files, run on the positive-mode tissue datasets (esophagus MSV000082614, stomach MSV000082618, small intestine MSV000082612, large intestine/cecum MSV000082616).",
    ),
    ("32766448", "e46a139901094b63af54cb0e8371d164"): (
        [],
        "Described as a single-spectrum spectral matching job at m/z 329.268 with no 50-Da window filter; not tied to a specific input dataset in the data-availability statement.",
    ),
    ("32766448", "b3dd83cc7874499f834a30c5c475d90d"): (
        [],
        "Described as a single-spectrum spectral matching job at m/z 279.231 with no 50-Da window filter; not tied to a specific input dataset in the data-availability statement.",
    ),
    ("32766448", "d86b3d7c69c646479ef2cf5e7a432ba8"): (
        ["MSV000082615", "MSV000082619", "MSV000082613", "MSV000082617"],
        "Methods describe this task as the negative-mode classical molecular networking from mzXML files, run on the negative-mode tissue datasets (esophagus MSV000082615, stomach MSV000082619, small intestine MSV000082613, large intestine/cecum MSV000082617).",
    ),
    ("32766448", "a6415577c1c24bc3823c9af5d9b5092c"): (
        ["MSV000082615", "MSV000082619", "MSV000082613", "MSV000082617"],
        "Methods describe this task as the negative-mode feature-based molecular networking, clustering MS1 data from the negative-mode tissue datasets (MSV000082615, MSV000082619, MSV000082613, MSV000082617).",
    ),
    ("32766448", "f3119aeae8ab43f2bf2614e75c36c6f7"): (
        ["MSV000084016"],
        "Data-availability paragraph pairs this task with the plasma samples from the carnitine-treatment experiments (MSV000084016).",
    ),
    ("32766448", "9480227e00ce42b385ab5a509aa57f81"): (
        [],
        "Described as a single-spectrum spectral matching job at m/z 357.278 with no 50-Da window filter; not tied to a specific input dataset in the data-availability statement.",
    ),
    ("32766448", "4592e7dfd96c440f8885fb312d50e124"): (
        ["MSV000082614", "MSV000082618", "MSV000082612", "MSV000082616"],
        "Methods describe this task as the positive-mode feature-based molecular networking, clustering MS1 data from the positive-mode tissue datasets (MSV000082614, MSV000082618, MSV000082612, MSV000082616).",
    ),
    ("32766448", "c06ea679a5354803b2be067b8d3c1ed2"): (
        ["MSV000083665"],
        "Data-availability paragraph pairs this task with the heart samples from the carnitine-treatment experiments (MSV000083665).",
    ),
    ("32766448", "8f98f1ffaa004b1e9d86347f41bf6132"): (
        ["MSV000084325"],
        "Data-availability paragraph pairs this task with the esophagus samples from the carnitine-treatment experiments (MSV000084325).",
    ),
    ("32766448", "57c502cc321d49ea89c42be899342420"): (
        ["MSV000084297"],
        "Data-availability paragraph pairs this task with the small-intestine samples from the carnitine-treatment experiments (MSV000084297).",
    ),
    ("32766448", "bcc18b721bc44d5ba957a002451f31bc"): (
        ["MSV000085142"],
        "Data-availability paragraph pairs this task with the large-intestine samples from the carnitine-treatment experiments (MSV000085142).",
    ),

    # -------------------------------------------------------------------
    # PMID 29668671 — Network Annotation Propagation (NAP). Methods
    # explicitly group the listed GNPS/NAP jobs as either (a) "NIST
    # library" benchmarks (no MASSIVE link), (b) "Fecal, Euphorbia
    # dendroides and Fungal" runs on MSV000080502 / MSV000081120 /
    # MSV000081671, or (c) CASMI-positive/negative validation (no
    # MASSIVE link).
    # -------------------------------------------------------------------

    # GNPS NIST-library networking jobs
    ("29668671", "229296bd89fc4eb19c4d4cb4e6d50744"): (
        [],
        "Methods list this among the GNPS networking jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "8ae2cbf410944c96a269e80670915851"): (
        [],
        "Methods list this among the GNPS networking jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "ee1233f263f94268ac62dc4cd358cd12"): (
        [],
        "Methods list this among the GNPS networking jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "00851eb8fb2c4050b581ab898b9d228e"): (
        [],
        "Methods list this among the GNPS networking jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "1f905afc070241a58c74672b40333ac0"): (
        [],
        "Methods list this among the GNPS networking jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "e6663cf00af64a928def7a70108a2b19"): (
        [],
        "Methods list this among the GNPS networking jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "f2f4d89b7dbc4fc0ae78591b36f71585"): (
        [],
        "Methods list this among the GNPS networking jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "c26168effc244aedb95fbea7de289aaf"): (
        [],
        "Methods list this among the GNPS networking jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "7e45eb1bd3c34cc9a8a27bf20c182f4d"): (
        [],
        "Methods list this among the GNPS networking jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "8b0b5a467da9416b81ab4f925a4f4b43"): (
        [],
        "Methods describe this as the NIST library subnetwork with cosine < 0.7; not tied to any of the listed MASSIVE accessions.",
    ),
    ("29668671", "aa3386fd782e4875b6109fb32a93eb5a"): (
        [],
        "Methods list this among the GNPS networking jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),

    # GNPS Fecal/Euphorbia/Fungal networking jobs
    ("29668671", "f0cabc92247d44789900944a69874e8a"): (
        ["MSV000080502", "MSV000081120", "MSV000081671"],
        "Methods describe this as one of the GNPS networking jobs run on the fecal, Euphorbia dendroides and fungal datasets (MSV000081120, MSV000080502, MSV000081671).",
    ),
    ("29668671", "ce2a564dbd704c0595494e04798b0233"): (
        ["MSV000080502", "MSV000081120", "MSV000081671"],
        "Methods describe this as one of the GNPS networking jobs run on the fecal, Euphorbia dendroides and fungal datasets (MSV000081120, MSV000080502, MSV000081671).",
    ),
    ("29668671", "b753797b0dad4f1e84142dd59c84615b"): (
        ["MSV000080502", "MSV000081120", "MSV000081671"],
        "Methods describe this as one of the GNPS networking jobs run on the fecal, Euphorbia dendroides and fungal datasets (MSV000081120, MSV000080502, MSV000081671).",
    ),

    # GNPS CASMI positive (no MASSIVE link)
    ("29668671", "231902c6d75f41df8403e454c96e8d4a"): (
        [],
        "Methods describe this as the CASMI positive-mode GNPS networking job; CASMI data come from the CASMI 2016 contest, not from the listed MASSIVE accessions.",
    ),

    # NAP NIST-library jobs (no MASSIVE link)
    ("29668671", "29d517e67067476bae97a32f2d4977e0"): (
        [],
        "Methods list this among the NAP jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "d270e79876cb48deb6aabd52a4fc647e"): (
        [],
        "Methods list this among the NAP jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "e2125577fe2646129becc248b96d42ba"): (
        [],
        "Methods list this among the NAP jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "81e01fe178d3424686079903d908b536"): (
        [],
        "Methods list this among the NAP jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "daa546b038604e5f83eaafb811bd0313"): (
        [],
        "Methods list this among the NAP jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "61c8a0d01309408f8ecceb5b31dab1a8"): (
        [],
        "Methods list this among the NAP jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "60fe9f77b3d04789997bf19aa1a0a828"): (
        [],
        "Methods list this among the NAP jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "53f8494ff9e8423697eebf4e98d287f0"): (
        [],
        "Methods list this among the NAP jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "c93a840100ec49bdbb3c12e5ed1e4790"): (
        [],
        "Methods list this among the NAP jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "5fd60b02f8ab4274bf45fd5b715b5e0b"): (
        [],
        "Methods list this among the NAP jobs for the NIST library benchmark; the NIST data are not one of the listed MASSIVE accessions.",
    ),
    ("29668671", "74e04164a8374929a4548655742c0a4f"): (
        [],
        "Methods describe this as the NAP NIST library subnetwork with cosine < 0.7; not tied to any of the listed MASSIVE accessions.",
    ),

    # NAP Fecal/Euphorbia/Fungal jobs
    ("29668671", "9b6bddc2ba154b1397a53c7f7933430a"): (
        ["MSV000080502", "MSV000081120", "MSV000081671"],
        "Methods describe this as one of the NAP jobs run on the fecal, Euphorbia dendroides and fungal datasets (MSV000081120, MSV000080502, MSV000081671).",
    ),
    ("29668671", "8ae3aa45bfe449d7969975189b14f429"): (
        ["MSV000080502", "MSV000081120", "MSV000081671"],
        "Methods describe this as one of the NAP jobs run on the fecal, Euphorbia dendroides and fungal datasets (MSV000081120, MSV000080502, MSV000081671).",
    ),
    ("29668671", "fb02f64992bb4a0fb46b0e4832e69597"): (
        ["MSV000080502", "MSV000081120", "MSV000081671"],
        "Methods describe this as one of the NAP jobs run on the fecal, Euphorbia dendroides and fungal datasets (MSV000081120, MSV000080502, MSV000081671).",
    ),

    # NAP CASMI positive / negative (no MASSIVE link)
    ("29668671", "7c5a16eba2eb42f88647e7d21e57f1bc"): (
        [],
        "Methods describe this as the CASMI positive-mode NAP job; CASMI data come from the CASMI 2016 contest, not from the listed MASSIVE accessions.",
    ),
    ("29668671", "e9745e159f6f433d9efb71e9813df29a"): (
        [],
        "Methods describe this as the CASMI negative-mode NAP job; CASMI data come from the CASMI 2016 contest, not from the listed MASSIVE accessions.",
    ),

    # -------------------------------------------------------------------
    # PMID 38471500 — Bile acid modifications. All listed task IDs are
    # MassQL queries / MassQL library searches / clustering jobs that
    # search across the entire GNPS/MassIVE repository. They are not
    # tied to any specific MASSIVE accession from the input list. The
    # dataset-specific classical molecular networking job
    # (a270b60e3d264097b5a603c8a93fc4f2 → MSV000080918) is not in our
    # task list.
    # -------------------------------------------------------------------
}

_BILEACID_MASSQL_TASKS = {
    # Stage 1 MassQL query links (proteomics2)
    "cfda47ab389744f89972cd8ce2c6ace4": "Stage 1 non-hydroxy",
    "a6e6d4b22a2543ec94d381c2a2034ff8": "Stage 1 mono-hydroxy",
    "c62f29789f954b738c5d62f76cc35b0f": "Stage 1 di-hydroxy",
    "0a8d98af013b481786604e6021cab004": "Stage 1 tri-hydroxy",
    "04a19695e1a24fbfa7be956e9b142be4": "Stage 1 tetra-hydroxy",
    "7552066dfc904e7290cd30780eec5a02": "Stage 1 penta-hydroxy",
    # Stage 2 MassQL query links
    "dd5c3268383a4b9e8122acdec4a8152d": "Stage 2 non-hydroxy",
    "7ed09cde325146e08acf6442e261c047": "Stage 2 mono-hydroxy",
    "912a4428469244a598da7f1920a96848": "Stage 2 di-hydroxy",
    "e326a42131d04979b917b17ccf178be9": "Stage 2 tri-hydroxy",
    "1b81ef8acd024c69bdb7e5f9302579fd": "Stage 2 tetra-hydroxy",
    "fc936525641341eab8a058f112fe2ae2": "Stage 2 penta-hydroxy",
    # Stage 1 library search
    "88e7bc8b87434f0e9f7bda5006dd7319": "Stage 1 library-search non-hydroxy",
    "7cd8b114c87447428e8183e4cafa78e1": "Stage 1 library-search mono-hydroxy",
    "a6d3696b93774e1096bb092015af636f": "Stage 1 library-search di-hydroxy",
    "7ac2036d971e4211882223c59726db96": "Stage 1 library-search tri-hydroxy",
    "6bde3266cb0c4e1aad48e6ea9206a96e": "Stage 1 library-search tetra-hydroxy",
    "ee683fb8798a4d1395999e22b1986a7d": "Stage 1 library-search penta-hydroxy",
    # Clustered spectra from Stage 1 query
    "75a705dd5c3c4ea7ab7135920cad9dc2": "Stage 1 clustering non-hydroxy",
    "88b52c909e54497f9fbfdcc4ccaa9cb3": "Stage 1 clustering mono-hydroxy",
    "11424cb43b4c493ba1740912f6d121a2": "Stage 1 clustering di-hydroxy",
    "85b060ec523f4955820ceed436b62885": "Stage 1 clustering tri-hydroxy",
    "b51812c1bc8e4d6bbf9ca20cbf9c13c7": "Stage 1 clustering tetra-hydroxy",
    "b8404e5531594ae4bf40a8dd37d5774a": "Stage 1 clustering penta-hydroxy",
    # Clustered spectra from Stage 2 query
    "31f0317fa1144f148201cf13ee16ff29": "Stage 2 clustering non-hydroxy",
    "63c1dc213d8647778b0c2d9e83262f2d": "Stage 2 clustering mono-hydroxy",
    "4f4c6d59d5dc450799df9a47421ad767": "Stage 2 clustering di-hydroxy",
    "40b2ead01c644b48bd2a2ef78f5b3ff5": "Stage 2 clustering tri-hydroxy",
    "843a5e48c5e84e3a8684907e6542cd02": "Stage 2 clustering tetra-hydroxy",
    "ce294c37b77a46acbc34d6d695478776": "Stage 2 clustering penta-hydroxy",
}

for _tid, _desc in _BILEACID_MASSQL_TASKS.items():
    CORRECTIONS[("38471500", _tid)] = (
        [],
        f"Methods describe this task as a {_desc} MassQL/clustering job run against the entire GNPS/MassIVE public repository; it is not tied to any specific MASSIVE accession from the input list.",
    )

# Classical molecular networking job pinned to the mouse fecal pellet dataset.
CORRECTIONS[("38471500", "a270b60e3d264097b5a603c8a93fc4f2")] = (
    ["MSV000080918"],
    "Methods state this is the classical molecular networking GNPS job used to obtain spectral counts from the mouse fecal pellet dataset MSV000080918 (delta-mass and amine heatmaps in Figures 3d-e and S3c).",
)


def main() -> None:
    rows = list(csv.DictReader(CSV_PATH.open(newline="", encoding="utf-8")))
    fieldnames = ["pmid", "filename", "task_id", "massive_ids", "reason", "error"]

    fixed = 0
    missing: list[tuple[str, str]] = []
    for r in rows:
        if not r.get("error") or "JSON parse failed" not in r["error"]:
            continue
        key = (r["pmid"], r["task_id"])
        if key not in CORRECTIONS:
            missing.append(key)
            continue
        mids, reason = CORRECTIONS[key]
        r["massive_ids"] = PIPE_SEP.join(mids)
        r["reason"] = reason
        r["error"] = ""
        fixed += 1

    if missing:
        print(f"WARNING: {len(missing)} failed rows have no manual correction:")
        for k in missing:
            print(f"  - {k}")

    with CSV_PATH.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    print(f"Fixed {fixed} rows.")


if __name__ == "__main__":
    main()
