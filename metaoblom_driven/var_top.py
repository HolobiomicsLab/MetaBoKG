"""Variance explained by each metadata field when only the 10% most intense features of each sample are kept.
Compounds (InChIKey first block) come from the source feature tables (top_features.py -> top_compounds.parquet),
metadata from the filled pan_redu.csv + paper_study_fields.csv. Same statistics as rerun_filled.py:
adjusted R2 across samples and within-study partial R2, on Jaccard distances.
Both columns ("all features", "top 10%") use the same samples: those with at least MIN compounds in their top 10%.
Run from the repo root. Outputs: r2_top.csv, r2_top_mtbls_mw.csv, r2_top_massive.csv
"""
import os, re, numpy as np, pandas as pd
from scipy.sparse import csr_matrix
W = os.path.dirname(os.path.abspath(__file__)); R = "mapping/csv_output/REDU/redu_metadata/"; MIN = 5
FIELDS = ["study", "NCBITaxonomy", "DataSource", "SampleType", "UBERONBodyPartName", "ChromatographyAndPhase", "Polarity", "MassSpectrometer",
          "SampleExtractionMethod", "SampleCollectionMethod", "InternalStandardsUsed", "BiologicalSex", "HealthStatus", "DOIDCommonName",
          "LifeStage", "Diet", "FastingStatus", "ColonizationStatus", "Country", "ENVOEnvironmentBiome", "ENVOEnvironmentMaterial", "FactorCategory", "PAPER_Provider", "PAPER_Approach", "PAPER_Focus", "PAPER_AnnotationMethod"]
def norm_provider(v):
    if pd.isna(v) or str(v).strip().lower() == "not stated": return None
    s = str(v).lower()
    for k in ["metabolon", "biocrates", "metabo-profile", "bgi", "west coast metabolomics", "okinawa", "swedish metabolomics", "zora", "broad"]:
        if k in s: return k
    return re.split(r"[/,(;]", re.sub(r"^in-house:\s*", "", s))[0].strip()[:40]
def norm(v):
    if pd.isna(v) or str(v).strip().lower() == "not stated": return None
    s = str(v).lower().strip(); return "other" if s.startswith("other") else s
C = pd.read_parquet(f"{W}/top_compounds.parquet")
m = pd.read_csv(R + "pan_redu.csv", low_memory=False); m = m[m.USI.isin(C.USI)].drop_duplicates("USI").set_index("USI"); m["study"] = m.ATTRIBUTE_DatasetAccession
pp = pd.read_csv(f"{W}/paper_study_fields.csv", index_col=0)
m["PAPER_Provider"] = m.study.map(pp.PAPER_PlatformProvider.map(norm_provider))
for c in ["Approach", "Focus", "AnnotationMethod"]: m["PAPER_" + c] = m.study.map(pp["PAPER_" + c].map(norm))
n = C[C.top].groupby("USI").ik.nunique(); keep = n[n >= MIN].index.intersection(m.index); m = m.loc[keep]; C = C[C.USI.isin(keep)]
print("samples", len(keep), "studies", m.study.nunique(), m.DataSource.value_counts().to_dict())
print("median compounds per sample: all", C.groupby("USI").ik.nunique().median(), "| top 10%", C[C.top].groupby("USI").ik.nunique().median())
def dist(P):
    si = {s: i for i, s in enumerate(keep)}; ci = {c: i for i, c in enumerate(P.ik.unique())}
    X = csr_matrix((np.ones(len(P)), (P.USI.map(si), P.ik.map(ci))), shape=(len(si), len(ci))); I = (X @ X.T).toarray(); d = X.sum(1).A1
    return 1 - I / (d[:, None] + d[None, :] - I)
DD = {"all": dist(C), "top": dist(C[C.top])}
def adjr2(D, lab):
    D2 = D ** 2; l = pd.factorize(lab)[0]; n = len(l); k = l.max() + 1
    if k < 2 or n - k < 1: return np.nan
    sst = D2.sum() / (2 * n); ssw = sum(D2[np.ix_(ix, ix)].sum() / (2 * len(ix)) for ix in (np.where(l == g)[0] for g in range(k)))
    return 1 - (ssw / (n - k)) / (sst / (n - 1)) if sst > 0 else np.nan
def one(D, M, f):
    ok = M[f].notna().values
    if M[f].nunique() < 2: return np.nan, np.nan
    a = adjr2(D[np.ix_(ok, ok)], M[f][ok].values); nu = M[ok].groupby("study")[f].nunique(); vs = nu[nu > 1].index; w = np.nan
    if f != "study" and len(vs) >= 2:
        s2 = ok & M.study.isin(vs).values; Rs = adjr2(D[np.ix_(s2, s2)], M.study[s2].values)
        w = (adjr2(D[np.ix_(s2, s2)], (M.study[s2] + "|" + M[f][s2].astype(str)).values) - Rs) / (1 - Rs)
    return a, w
pd.set_option("display.width", 250)
for TAG, SEL in [("", None), ("_mtbls_mw", ["MetaboLights", "Workbench"]), ("_massive", ["GNPS"])]:
    sel = np.ones(len(m), bool) if SEL is None else m.DataSource.isin(SEL).values; M = m[sel]; rows = []
    for f in FIELDS:
        if M[f].nunique() < 2: continue
        nu = M[M[f].notna()].groupby("study")[f].nunique()
        a, t = one(DD["all"][np.ix_(sel, sel)], M, f), one(DD["top"][np.ix_(sel, sel)], M, f)
        rows.append((f, int(M[f].notna().sum()), M[f].nunique(), a[0], t[0], int((nu > 1).sum()), a[1], t[1]))
    res = pd.DataFrame(rows, columns=["field", "n", "levels", "adjR2_all", "adjR2_top10", "studies_where_varies", "within_all", "within_top10"]).round(3)
    res.to_csv(f"{W}/r2_top{TAG}.csv", index=False); print("\n####", TAG or "_all", "samples", int(sel.sum()), "studies", M.study.nunique()); print(res.to_string())
