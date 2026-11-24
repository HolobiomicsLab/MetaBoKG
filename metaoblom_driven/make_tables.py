"""Print the README result tables (markdown) from the latest run."""
import os, numpy as np, pandas as pd
W = os.path.dirname(os.path.abspath(__file__))
N = {"study": "Study", "NCBITaxonomy": "Organism", "DataSource": "Repository", "SampleType": "Sample type", "UBERONBodyPartName": "Body part",
     "ChromatographyAndPhase": "Chromatography", "Polarity": "Polarity", "MassSpectrometer": "Instrument", "SampleExtractionMethod": "Extraction method",
     "SampleCollectionMethod": "Collection method", "InternalStandardsUsed": "Internal standards", "BiologicalSex": "Sex", "HealthStatus": "Health status",
     "DOIDCommonName": "Disease", "LifeStage": "Life stage", "Diet": "Diet", "FastingStatus": "Fasting status", "ColonizationStatus": "Colonization status",
     "Country": "Country", "PAPER_Provider": "Platform provider (paper)", "PAPER_Approach": "Targeted vs untargeted (paper)", "PAPER_Focus": "Focus (paper)",
     "PAPER_AnnotationMethod": "Annotation method (paper)", "Provider": "Platform provider (paper)", "Approach": "Targeted vs untargeted (paper)",
     "Focus": "Focus (paper)", "AnnotationMethod": "Annotation method (paper)", "extr_before": "Extraction method, before fill", "country_before": "Country, before fill"}
pc = lambda v: "n/a" if pd.isna(v) else f"{100 * v:.1f}%"
it = lambda v: f"{int(v):,}"
log = pd.read_csv(f"{W}/fill_log.csv"); ok = log[log.status == "ok"]
print("STATUS", log.status.value_counts().to_dict(), "\n")
g = ok.groupby("field").agg(s=("study", "nunique"), c=("cells_filled", "sum")); m = ok[ok.study.str.startswith("MSV")].groupby("field").agg(s=("study", "nunique"), c=("cells_filled", "sum")).reindex(g.index).fillna(0)
print("| Field | Studies filled | Cells filled | of which MassIVE studies | of which MassIVE cells |\n| --- | --- | --- | --- | --- |")
for f in g.sort_values("c", ascending=False).index: print(f"| {f} | {g.s[f]} | {it(g.c[f])} | {int(m.s[f])} | {it(m.c[f])} |")
for tag, title in [("", "ALL"), ("_mtbls_mw", "MTBLS/MW"), ("_massive", "MASSIVE")]:
    r = pd.read_csv(f"{W}/r2_filled{tag}.csv"); r = r[r.levels_after >= 2].sort_values("adjR2_after", ascending=False)
    print(f"\n{title}\n| Field | Before: samples | Before: across samples | After: samples | After: across samples | Within a study (after) | Studies where it varies |\n| --- | --- | --- | --- | --- | --- | --- |")
    for x in r.itertuples():
        b = pc(x.adjR2_before) if x.levels_before >= 2 else "n/a"
        print(f"| {N[x.factor]} | {it(x.n_before)} | {b} | {it(x.n_after)} | {pc(x.adjR2_after)} | {pc(x.within_study_partial)} | {x.studies_where_varies} |")
o = {t: pd.read_csv(f"{W}/pair_overlap_filled{t}.csv").set_index("field") for t in ("", "_mtbls_mw", "_massive")}
print("\nOVERLAP\n| Field matched | MTBLS/MW: same | MTBLS/MW: different | MTBLS/MW: ratio | MassIVE: same | MassIVE: different | MassIVE: ratio |\n| --- | --- | --- | --- | --- | --- | --- |")
fs = list(o[""].sort_values("ratio", ascending=False).index)
def cell(t, f):
    if f not in o[t].index: return "n/a | n/a | n/a"
    x = o[t].loc[f]; return f"{x.jac_same:.3f} | {x.jac_diff:.3f} | {x.ratio:.1f}x"
for f in fs: print(f"| {N.get(f, f)} | {cell('_mtbls_mw', f)} | {cell('_massive', f)} |")
print("\nMODELS")
for t in ("_mtbls_mw", "_massive", ""):
    md = pd.read_csv(f"{W}/pair_model_filled{t}.csv")
    for name, q in md.groupby("model", sort=False):
        q = q[q.field != "logsize_diff"].sort_values("coef", ascending=False)
        print(t or "_all", "|", name, "| R2", q.R2.iat[0], "| pairs", it(q.pairs.iat[0]), "|", "; ".join(f"{N.get(a, a)} {b:+.2f}" for a, b in zip(q.field, q.coef)))
w = pd.read_csv(f"{W}/within_filled.csv")
print("\nWITHIN GROUPS\n| Group | Field | Before: samples | Before: across the group | Before: within a study | After: samples | After: across the group | After: within a study (studies) |\n| --- | --- | --- | --- | --- | --- | --- | --- |")
for x in w.itertuples():
    if x.levels_after < 2: continue
    print(f"| {x.group} | {N[x.field]} | {it(x.n_before)} | {pc(x.adjR2_before)} | {pc(x.within_before)} | {it(x.n_after)} | {pc(x.adjR2_after)} | {pc(x.within_after)} ({x.studies_vary_after}) |")
