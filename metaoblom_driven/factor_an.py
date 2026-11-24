"""How much of the annotated metabolome do the declared experimental factors explain?
Same samples, compounds and Jaccard distances as rerun_filled.py; Factor/FactorCategory/FactorValue from the filled pan_redu.csv.
 1. per study x factor: adjusted R2 of the factor levels inside the study            -> factor_within.csv
 2. per category: summary of 1 + pooled within-study partial R2                      -> factor_category.csv
 3. across samples: adj R2 of "the study has a factor of category c" and of the full category set -> factor_across.csv
Numeric factors with more than 6 values are cut in tertiles. A factor is tested in a study when it has >= 2 levels
with >= 2 samples each and at most n/2 levels (identifiers and replicate numbers are dropped by this rule).
Run from the repo root.
"""
import os, sys, json
import numpy as np, pandas as pd
from scipy.sparse import csr_matrix
W = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, W)
from factor_cat import cat
R = "mapping/csv_output/REDU/redu_metadata/"; ORG = ["9606|Homo sapiens", "10090|Mus musculus"]
sub = pd.read_parquet(f"{W}/sub.parquet")[["samp", "USI"]]
p = pd.read_parquet(f"{W}/pairs.parquet"); p["samp"] = p.samp.str.strip("<>"); p["ik"] = p.ik.str.strip('"').str[:14]; p = p.drop_duplicates()
m = pd.read_csv(R + "pan_redu.csv", low_memory=False); m = m[m.USI.isin(sub.USI)].merge(sub, on="USI").set_index("samp")
m = m[m.NCBITaxonomy.isin(ORG) | (m.DataSource == "GNPS")]; m["study"] = m.ATTRIBUTE_DatasetAccession
n = p.groupby("samp").ik.nunique(); keep = n[n >= 10].index.intersection(m.index); p = p[p.samp.isin(keep)]; m = m.loc[keep]
si = {s: i for i, s in enumerate(keep)}; ci = {c: i for i, c in enumerate(p.ik.unique())}
X = csr_matrix((np.ones(len(p)), (p.samp.map(si), p.ik.map(ci))), shape=(len(si), len(ci)))
I = (X @ X.T).toarray(); d = X.sum(1).A1; D = 1 - I / (d[:, None] + d[None, :] - I)
m["src"] = np.where(m.DataSource == "GNPS", "MassIVE", "MetaboLights/Workbench"); m["pos"] = np.arange(len(m))
print("samples", len(m), "studies", m.study.nunique(), "| with Factor", m.study[m.Factor.notna()].nunique(), "| with FactorValue", m.study[m.FactorValue.notna()].nunique())

def adjr2(D, lab):
    D2 = D ** 2; l = pd.factorize(lab)[0]; n = len(l); k = l.max() + 1
    if k < 2 or n - k < 1: return np.nan
    sst = D2.sum() / (2 * n)
    if sst == 0: return np.nan
    ssw = sum(D2[np.ix_(ix, ix)].sum() / (2 * len(ix)) for ix in (np.where(l == g)[0] for g in range(k)))
    return 1 - (ssw / (n - k)) / (sst / (n - 1))
def levels(s):
    s = s.dropna().astype(str).str.strip(); s = s[~s.str.lower().isin(["", "na", "n/a", "nan", "-", "not applicable", "none", "unknown", "missing value"])]
    num = pd.to_numeric(s, errors="coerce")
    if num.notna().all() and num.nunique() > 6: s = pd.qcut(num, 3, duplicates="drop").astype(str)
    c = s.value_counts(); s = s[s.isin(c[c >= 2].index)]
    return s if 2 <= s.nunique() <= len(s) / 2 else None

MC = pd.read_csv(f"{W}/factor_massive.csv"); MC = {(a, b): c for a, b, c in zip(MC.study, MC.factor, MC.category)}  # categories given by the paper pass
BIO = lambda c: c not in ("technical", "subject", "group", "other")
rows, lab = [], {}  # lab[(study, name)] -> per-sample label
for st, g in m.groupby("study"):
    if len(g) < 6 or g.FactorValue.isna().all(): continue
    F = pd.DataFrame([json.loads(x) if isinstance(x, str) else {} for x in g.FactorValue], index=g.index)
    ref = {}
    for c in ["UBERONBodyPartName", "Polarity"]:
        l = levels(g[c]); ix = g.pos[l.index].values if l is not None else []
        ref[c] = adjr2(D[np.ix_(ix, ix)], l.values) if l is not None else np.nan
    used = {}
    for f in F.columns:
        l = levels(F[f])
        if l is None: continue
        ix = g.pos[l.index].values; c = MC.get((st, f)) or cat(f)
        rows.append((st, g.src.iat[0], f, c, len(g), len(l), l.nunique(), adjr2(D[np.ix_(ix, ix)], l.values), ref["UBERONBodyPartName"], ref["Polarity"])); used[f] = (c, l)
    groups = [("design", [f for f, (c, _) in used.items() if BIO(c)])] + [(c, [f for f, (c2, _) in used.items() if c2 == c]) for c in sorted({c for c, _ in used.values()})]
    for name, sel in groups:
        if not sel: continue
        J = pd.concat([used[f][1] for f in sel], axis=1, join="inner")
        L = levels(pd.Series(["|".join(r) for r in J.astype(str).values], index=J.index, dtype=object)) if len(J) else None
        if L is not None: lab[(st, name)] = L
Wn = pd.DataFrame(rows, columns=["study", "source", "factor", "category", "n_study", "n_tested", "levels", "adjR2", "adjR2_body_part", "adjR2_polarity"]).round(3)
Wn.to_csv(f"{W}/factor_within.csv", index=False)

def pooled(name, src=None):
    """within-study partial R2 pooled over the studies having this label: (R2[study x label] - R2[study]) / (1 - R2[study])"""
    L = pd.concat([v.rename("l") for (st, nm), v in lab.items() if nm == name and (src is None or m.src[v.index[0]] == src)] or [pd.Series(dtype=str, name="l")])
    if L.empty: return 0, 0, np.nan
    ix = m.pos[L.index].values; S = m.study[L.index]; Dx = D[np.ix_(ix, ix)]
    if S.nunique() < 2: return 1, len(L), adjr2(Dx, L.values)
    Rs = adjr2(Dx, S.values); return S.nunique(), len(L), (adjr2(Dx, (S + "|" + L).values) - Rs) / (1 - Rs)
out = []
for src in [None, "MetaboLights/Workbench", "MassIVE"]:
    w = Wn if src is None else Wn[Wn.source == src]
    for c in ["design"] + sorted(Wn.category.unique()):
        x = w if c == "design" else w[w.category == c]; x = x.dropna(subset=["adjR2"])
        if c == "design": x = x[x.category.map(BIO)]
        ns, n_, pr = pooled(c, src)
        if x.empty: continue
        out.append((src or "all", c, x.study.nunique(), len(x), x.adjR2.median(), x.adjR2.quantile(.25), x.adjR2.quantile(.75), (x.adjR2 > .1).mean(), ns, n_, pr))
C = pd.DataFrame(out, columns=["set", "category", "studies", "factors", "median_adjR2", "q25", "q75", "share_R2_above_0.1", "pooled_studies", "pooled_samples", "pooled_within_study_partial"]).round(3)
C.to_csv(f"{W}/factor_category.csv", index=False); pd.set_option("display.width", 250, "display.max_rows", 200); print(C.to_string())

# across samples: does knowing what a study varies say anything about its compounds?
cats = m.FactorCategory.fillna("").str.split("|"); out = []
for src in [None, "MetaboLights/Workbench", "MassIVE"]:
    s = m.Factor.notna().values & ((m.src == src).values if src else True); Dx = D[np.ix_(s, s)]
    out.append((src or "all", "study", int(s.sum()), m.study[s].nunique(), adjr2(Dx, m.study[s].values)))
    out.append((src or "all", "FactorCategory (set)", int(s.sum()), m.FactorCategory[s].nunique(), adjr2(Dx, m.FactorCategory[s].values)))
    for c in sorted({x for l in cats[s] for x in l if x}):
        has = cats[s].map(lambda l: c in l); out.append((src or "all", "has " + c, int(has.sum()), m.study[s][has.values].nunique(), adjr2(Dx, has.values)))
A = pd.DataFrame(out, columns=["set", "label", "n_samples_or_with", "levels_or_studies", "adjR2"]).round(3); A.to_csv(f"{W}/factor_across.csv", index=False); print(A.to_string())
print("\nstrongest and weakest factors (n_tested >= 20):"); x = Wn[Wn.n_tested >= 20].sort_values("adjR2", ascending=False); print(pd.concat([x.head(25), x.tail(10)]).to_string())
