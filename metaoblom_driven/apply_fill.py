"""Apply paper-derived fills (fill/out_*.jsonl) to Pan-ReDU.

Only missing cells are filled, only for biological samples (not QC / blank /
standards) of the study, optionally restricted to one body part. Writes:
  fill_log.csv            every proposed value, with status and evidence quote
  paper_study_fields.csv  PAPER_* study-level fields (not Pan-ReDU columns)
and updates in place (originals: *.original.*):
  mapping/csv_output/REDU/redu_metadata/pan_redu.csv   (derived CSV)
  test/data/redu_metadata.tsv                          (raw Pan-ReDU)
Run from the repo root:  .venv/bin/python metaoblom_driven/apply_fill.py [--dry]
"""
import csv, glob, json, os, re, sys
import pandas as pd

W = os.path.dirname(os.path.abspath(__file__))
CSV = "mapping/csv_output/REDU/redu_metadata/pan_redu.csv"
TSV = "test/data/redu_metadata.tsv"
DRY = "--dry" in sys.argv
NON_BIO = {"pool_QC", "blank_analysis", "molecular_standards"}

ins = open(f"{W}/fill/INSTRUCTIONS.md").read()
VOCAB = {}
for f in ["SampleCollectionMethod", "SampleExtractionMethod", "ChromatographyAndPhase",
          "IonizationSourceAndPolarity", "BiologicalSex", "HealthStatus", "LifeStage",
          "Diet", "FastingStatus", "ColonizationStatus"]:
    line = re.search(rf"^- {f}.*?: (.*)$", ins, re.M).group(1)
    VOCAB[f] = {v.strip() for v in line.split("|")}
FREE = {"InternalStandardsUsed", "Country", "DOIDCommonName"}

recs = []
for p in sorted(glob.glob(f"{W}/fill/out_*.jsonl")):
    for i, l in enumerate(open(p)):
        l = l.strip()
        if not l:
            continue
        try:
            r = json.loads(l)
        except Exception:
            recs.append({"study": "?", "field": "PARSE_ERROR", "value": l[:200], "file": os.path.basename(p)})
            continue
        r["file"] = os.path.basename(p)
        recs.append(r)
log = pd.DataFrame(recs)
log["scope_body_part"] = log.get("scope_body_part", "all").fillna("all")
log["value"] = log.value.astype(str).str.strip()

def status(r):
    if r.field in VOCAB:
        return "ok" if r.value in VOCAB[r.field] else "rejected: not in vocabulary"
    if r.field in FREE:
        return "rejected: empty" if r.value.lower() in ("", "not stated", "nan") else "ok"
    if r.field.startswith("PAPER_"):
        return "paper-only"
    return "note"
log["status"] = log.apply(status, axis=1)
# manual rejections, from the doubts the reading agents reported themselves
SUBJECT = {"BiologicalSex", "HealthStatus", "LifeStage", "Diet", "FastingStatus", "DOIDCommonName", "ColonizationStatus"}
COHORT_SUBSET = {"MTBLS2245", "MTBLS3476", "MTBLS407", "MTBLS290", "MTBLS358", "MTBLS2573"}  # deposited samples != paper cohort
SPECIFIC = {("MTBLS1876", "HealthStatus"): "samples include NIST SRM 1950 pooled plasma",
            ("ST000990", "SampleExtractionMethod"): "MTBE-methanol ratio ~3.3:1, not 3:1",
            ("MTBLS9526", "FastingStatus"): "assumed from terminal blood sample",
            ("MSV000082891", "Country"): "inferred from animal supplier"}
mismatch = set(log[(log.field == "NOTE") & log.value.str.contains("paper mismatch", case=False)].study)
for i, r in log[log.status == "ok"].iterrows():
    if r.study in mismatch: log.loc[i, "status"] = "rejected: paper does not match study"
    elif r.study in COHORT_SUBSET and r.field in SUBJECT: log.loc[i, "status"] = "rejected: paper cohort differs from deposited samples"
    elif (r.study, r.field) in SPECIFIC: log.loc[i, "status"] = "rejected: " + SPECIFIC[(r.study, r.field)]
# conflicting values for the same study/field/scope -> reject both
ok = log[log.status == "ok"]
dup = ok.groupby(["study", "field", "scope_body_part"]).value.nunique()
for k in dup[dup > 1].index:
    log.loc[(log.study == k[0]) & (log.field == k[1]) & (log.scope_body_part == k[2]) & (log.status == "ok"), "status"] = "rejected: conflicting values"

# a "not stated" from the study's own paper is replaced by the value found in the protocol paper it points to (out_p*.jsonl)
po = log[log.status == "paper-only"].copy(); po["ns"] = po.value.str.lower().str.startswith("not stated")
paper = po.sort_values("ns", kind="stable").drop_duplicates(["study", "field"]).pivot(index="study", columns="field", values="value")
paper.to_csv(f"{W}/paper_study_fields.csv")

df = pd.read_csv(CSV.replace(".csv", ".original.csv"), low_memory=False)  # always start from the original
bio = ~df.SampleType.isin(NON_BIO)
changes = {}  # USI -> {field: value}
log["cells_filled"] = 0
orig = df.copy()
for idx, r in log[log.status == "ok"].iterrows():
    st = (orig.ATTRIBUTE_DatasetAccession == r.study) & bio
    sc = st & (orig.UBERONBodyPartName == r.scope_body_part) if r.scope_body_part != "all" else st
    # the paper says the value holds for all samples; if Pan-ReDU already has another value there, the
    # property is not uniform (or the two sources disagree): do not mix them inside one study.
    # Subject-level fields are checked over the whole study, protocol fields within the body part.
    ex = orig.loc[st if r.field in SUBJECT else sc, r.field].dropna().astype(str)
    if (ex != str(r.value)).any():
        log.loc[idx, "status"] = "rejected: study already has another value for this field"
        continue
    m = sc & df[r.field].isna()
    log.loc[idx, "cells_filled"] = int(m.sum())
    if df[r.field].dtype != object:
        df[r.field] = df[r.field].astype(object)
    df.loc[m, r.field] = r.value
    for u in df.USI[m]:
        changes.setdefault(u, {})[r.field] = r.value
log.to_csv(f"{W}/fill_log.csv", index=False)
print(log.status.value_counts().to_string())
print("\ncells filled per field:\n", log[log.status == "ok"].groupby("field").agg(studies=("study", "nunique"), cells=("cells_filled", "sum")).to_string())
print("rows touched:", len(changes))
if DRY:
    sys.exit()

# derived columns, same logic as mapping/script.py:pan_redu_to_dfs
ch = df.USI.isin(changes.keys())
d = df.loc[ch]
df.loc[ch, "Polarity"] = d.IonizationSourceAndPolarity.astype(str).str.extract(r"\((.*?)\)")[0]
df.loc[ch, "IonizationSource"] = d.IonizationSourceAndPolarity.astype(str).str.replace(r"\s*\(.*?\)", "", regex=True)
d = df.loc[ch]
src = ["NCBITaxonomy", "Country", "ENVOEnvironmentBiomeIndex", "ENVOEnvironmentMaterialIndex", "BiologicalSex", "LifeStage", "HealthStatus", "AgeInYears"]
df.loc[ch, "iri_source"] = d[src].apply(lambda x: "_".join(x.dropna().astype(str)), axis=1)
df.loc[ch, "iri_ms"] = d[["MassSpectrometer", "Polarity", "IonizationSource"]].apply(lambda x: "_".join(x.dropna().astype(str)), axis=1)
df.to_csv(CSV, index=False)
print("updated", CSV)

# raw TSV: line-wise, only "missing value" cells of the touched USIs
tmp = TSV + ".tmp"; n = 0
with open(TSV.replace(".tsv", ".original.tsv"), newline="") as fi, open(tmp, "w", newline="") as fo:
    head = fi.readline(); fo.write(head)
    cols = head.rstrip("\n").split("\t"); ci = {c: i for i, c in enumerate(cols)}; ui = ci["USI"]
    for line in fi:
        parts = line.rstrip("\n").split("\t")
        c = changes.get(parts[ui]) if len(parts) == len(cols) else None
        if c:
            hit = False
            for f, v in c.items():
                if parts[ci[f]] == "missing value":
                    parts[ci[f]] = v; hit = True
            if hit:
                n += 1; line = "\t".join(parts) + "\n"
        fo.write(line)
os.replace(tmp, TSV)
print("updated", TSV, "rows changed:", n)

# experimental-design columns (Factor, FactorCategory, FactorValue)
sys.path.insert(0, W); import apply_factor; apply_factor.run()
# ENVO biome and material read in the papers
import apply_envo; apply_envo.run()
