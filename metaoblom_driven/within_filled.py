"""Same as within.py (what explains compound profiles inside the two largest
protocol-homogeneous groups), on the original and on the filled Pan-ReDU.
Run from the repo root. Output: within_filled.csv"""
import os, numpy as np, pandas as pd
from scipy.sparse import csr_matrix
W = os.path.dirname(os.path.abspath(__file__)); R = "mapping/csv_output/REDU/redu_metadata/"
sub = pd.read_parquet(f"{W}/sub.parquet")[["samp", "USI"]]
p = pd.read_parquet(f"{W}/pairs.parquet"); p["samp"] = p.samp.str.strip("<>"); p["ik"] = p.ik.str.strip('"').str[:14]; p = p.drop_duplicates()
cl = pd.read_csv(f"{W}/clusters.csv"); cl["n"] = cl.cluster.map(cl.cluster.value_counts())
def load(f):
    m = pd.read_csv(R + f, low_memory=False); m = m[m.USI.isin(sub.USI)].merge(sub, on="USI").set_index("samp"); m["study"] = m.ATTRIBUTE_DatasetAccession; return m
B, A = load("pan_redu.original.csv"), load("pan_redu.csv")
def adjr2(D, lab):
    D2 = D ** 2; l = pd.factorize(lab)[0]; n = len(l); k = l.max() + 1
    if k < 2 or n - k < 1: return np.nan
    sst = D2.sum() / (2 * n); ssw = sum(D2[np.ix_(ix, ix)].sum() / (2 * len(ix)) for ix in (np.where(l == g)[0] for g in range(k)))
    return 1 - (ssw / (n - k)) / (sst / (n - 1))
F = ["study", "NCBITaxonomy", "UBERONBodyPartName", "Polarity", "MassSpectrometer", "SampleExtractionMethod", "SampleCollectionMethod", "BiologicalSex", "HealthStatus", "DOIDCommonName", "LifeStage", "Diet", "FastingStatus", "ColonizationStatus", "Country"]
rows = []
for name, studies in [("A Metabolon", cl[cl.n == 25].study), ("B Yanagida", cl[cl.n == 13].study)]:
    idx = A.index[A.study.isin(studies)]; q = p[p.samp.isin(idx)]; n = q.groupby("samp").ik.nunique(); keep = n[n >= 10].index; q = q[q.samp.isin(keep)]
    si = {s: i for i, s in enumerate(keep)}; ci = {c: i for i, c in enumerate(q.ik.unique())}
    X = csr_matrix((np.ones(len(q)), (q.samp.map(si), q.ik.map(ci))), shape=(len(si), len(ci))); I = (X @ X.T).toarray(); d = X.sum(1).A1; D = 1 - I / (d[:, None] + d[None, :] - I)
    print(name, "samples", len(keep), "compounds", len(ci))
    for f in F:
        r = [name, f]
        for M in (B.loc[keep], A.loc[keep]):
            ok = M[f].notna().values
            if M[f].nunique() < 2: r += [int(ok.sum()), int(M[f].nunique()), np.nan, 0, np.nan]; continue
            a = adjr2(D[np.ix_(ok, ok)], M[f][ok].values); nu = M[ok].groupby("study")[f].nunique(); vs = nu[nu > 1].index; w = np.nan
            if f != "study" and len(vs) >= 1:
                s2 = ok & M.study.isin(vs).values; Rs = adjr2(D[np.ix_(s2, s2)], M.study[s2].values) if len(vs) > 1 else 0.0
                Rsf = adjr2(D[np.ix_(s2, s2)], (M.study[s2] + "|" + M[f][s2].astype(str)).values); w = (Rsf - Rs) / (1 - Rs)
            r += [int(ok.sum()), int(M[f].nunique()), a, len(vs), w]
        rows.append(r)
c = ["group", "field"] + [f"{x}_{t}" for t in ("before", "after") for x in ("n", "levels", "adjR2", "studies_vary", "within")]
res = pd.DataFrame(rows, columns=c).round(3); res.to_csv(f"{W}/within_filled.csv", index=False)
pd.set_option("display.width", 250); print(res.to_string())
