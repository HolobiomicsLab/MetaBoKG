"""Rerun of the metadata-importance analysis on the paper-filled Pan-ReDU.

Same samples and compound sets as the first run (sub.parquet, pairs.parquet);
metadata come from pan_redu.original.csv (before) and pan_redu.csv (after),
plus the study-level PAPER_* fields of paper_study_fields.csv.
Run from the repo root:  .venv/bin/python metaoblom_driven/rerun_filled.py
Outputs: r2_filled.csv, studypairs_filled.parquet, pair_model_filled.csv
"""
import os, re
import numpy as np, pandas as pd
from scipy.sparse import csr_matrix

W = os.path.dirname(os.path.abspath(__file__))
R = "mapping/csv_output/REDU/redu_metadata/"
ORG = ["9606|Homo sapiens", "10090|Mus musculus"]
FIELDS = ["DataSource", "SampleType", "UBERONBodyPartName", "ChromatographyAndPhase", "Polarity", "MassSpectrometer",
          "SampleExtractionMethod", "SampleCollectionMethod", "InternalStandardsUsed", "BiologicalSex",
          "HealthStatus", "DOIDCommonName", "LifeStage", "Diet", "FastingStatus", "ColonizationStatus", "Country", "ENVOEnvironmentBiome", "ENVOEnvironmentMaterial"]
PAPER = ["Provider", "Approach", "Focus", "AnnotationMethod"]

def norm_provider(v):
    if pd.isna(v) or str(v).strip().lower() == "not stated": return None
    s = str(v).lower()
    for k in ["metabolon", "biocrates", "metabo-profile", "bgi", "west coast metabolomics", "okinawa", "swedish metabolomics", "zora", "broad"]:
        if k in s: return k
    s = re.sub(r"^in-house:\s*", "", s)
    return re.split(r"[/,(;]", s)[0].strip()[:40]
def norm(v):
    if pd.isna(v) or str(v).strip().lower() == "not stated": return None
    s = str(v).lower().strip()
    return "other" if s.startswith("other") else s

sub = pd.read_parquet(f"{W}/sub.parquet")[["samp", "USI"]]
p = pd.read_parquet(f"{W}/pairs.parquet"); p["samp"] = p.samp.str.strip("<>"); p["ik"] = p.ik.str.strip('"').str[:14]; p = p.drop_duplicates()
paper = pd.read_csv(f"{W}/paper_study_fields.csv", index_col=0)
paper = pd.DataFrame({"Provider": paper.PAPER_PlatformProvider.map(norm_provider), "Approach": paper.PAPER_Approach.map(norm),
                      "Focus": paper.PAPER_Focus.map(norm), "AnnotationMethod": paper.PAPER_AnnotationMethod.map(norm)})

def load(path):
    m = pd.read_csv(R + path, low_memory=False)
    m = m[m.USI.isin(sub.USI)].merge(sub, on="USI").set_index("samp")
    m = m[m.NCBITaxonomy.isin(ORG) | (m.DataSource == "GNPS")]; m["study"] = m.ATTRIBUTE_DatasetAccession
    return m
before, after = load("pan_redu.original.csv"), load("pan_redu.csv")
for c in PAPER: after[c] = after.study.map(paper[c])

n = p.groupby("samp").ik.nunique(); keep = n[n >= 10].index.intersection(after.index)
p = p[p.samp.isin(keep)]; before, after = before.loc[keep], after.loc[keep]
si = {s: i for i, s in enumerate(keep)}; ci = {c: i for i, c in enumerate(p.ik.unique())}
X = csr_matrix((np.ones(len(p)), (p.samp.map(si), p.ik.map(ci))), shape=(len(si), len(ci)))
I = (X @ X.T).toarray(); d = X.sum(1).A1; D = 1 - I / (d[:, None] + d[None, :] - I)
D_ALL, B_ALL, A_ALL, P_ALL = D, before, after, p
print("samples", len(keep), "studies", after.study.nunique(), "| studies with paper fields:", after.study[after.Provider.notna() | after.Approach.notna()].nunique())

def adjr2(D, lab):
    D2 = D ** 2; l = pd.factorize(lab)[0]; n = len(l); k = l.max() + 1
    if k < 2 or n - k < 1: return np.nan, k
    sst = D2.sum() / (2 * n); ssw = sum(D2[np.ix_(ix, ix)].sum() / (2 * len(ix)) for ix in (np.where(l == g)[0] for g in range(k)))
    return 1 - (ssw / (n - k)) / (sst / (n - 1)), k
def one(M, f):
    ok = M[f].notna().values
    if M[f].nunique() < 2: return ok.sum(), 0, np.nan, 0, np.nan
    a, k = adjr2(D[np.ix_(ok, ok)], M[f][ok].values)
    nu = M[ok].groupby("study")[f].nunique(); vs = nu[nu > 1].index; w = np.nan
    if len(vs) >= 2:
        s2 = ok & M.study.isin(vs).values; Rs = adjr2(D[np.ix_(s2, s2)], M.study[s2].values)[0]
        Rsf = adjr2(D[np.ix_(s2, s2)], (M.study[s2] + "|" + M[f][s2].astype(str)).values)[0]; w = (Rsf - Rs) / (1 - Rs)
    return ok.sum(), k, a, len(vs), w

for TAG, SEL in [("", None), ("_mtbls_mw", ["MetaboLights", "Workbench"]), ("_massive", ["GNPS"])]:
    sel = np.ones(len(A_ALL), bool) if SEL is None else A_ALL.DataSource.isin(SEL).values
    D = D_ALL[np.ix_(sel, sel)]; before, after = B_ALL[sel], A_ALL[sel]; p = P_ALL[P_ALL.samp.isin(after.index)]
    print("\n" + "#" * 30, TAG or "_all", "| samples", sel.sum(), "| studies", after.study.nunique())
    rows = []
    for f in ["study", "NCBITaxonomy"] + FIELDS:
        b, a = one(before, f), one(after, f)
        rows.append((f, b[0], a[0], b[1], a[1], b[2], a[2], a[3], a[4], b[3], b[4]))
    for f in PAPER:
        a = one(after, f); rows.append(("PAPER_" + f, 0, a[0], 0, a[1], np.nan, a[2], a[3], a[4], 0, np.nan))
    res = pd.DataFrame(rows, columns=["factor", "n_before", "n_after", "levels_before", "levels_after", "adjR2_before", "adjR2_after", "studies_where_varies", "within_study_partial", "studies_where_varies_before", "within_study_partial_before"]).round(3)
    res.to_csv(f"{W}/r2_filled{TAG}.csv", index=False); pd.set_option("display.width", 250); print(res.to_string())

    # same comparison restricted to samples where the factor is known AFTER the fill and study is known:
    # how much of the study effect does each factor account for? (adjR2 factor / adjR2 study on the same samples)
    print("\nshare of the study effect captured (same samples):")
    for f in ["UBERONBodyPartName", "MassSpectrometer", "SampleExtractionMethod", "Provider", "Approach", "Focus", "AnnotationMethod", "Country"]:
        ok = after[f].notna().values
        if after[f][ok].nunique() < 2: continue
        a = adjr2(D[np.ix_(ok, ok)], after[f][ok].values)[0]; s = adjr2(D[np.ix_(ok, ok)], after.study[ok].values)[0]
        print("  %-24s n=%4d  factor %.3f / study %.3f = %.2f" % (f, ok.sum(), a, s, a / s))
    combo = (after.Provider.fillna("?") + "|" + after.Approach.fillna("?") + "|" + after.Focus.fillna("?") + "|" + after.AnnotationMethod.fillna("?"))
    ok = (after.Provider.notna() & after.UBERONBodyPartName.notna()).values
    if ok.sum() < 50: ok[:] = False
    if ok.any(): print("  provider+approach+focus+annotation: %.3f ; + body part: %.3f ; study: %.3f (n=%d)" % (
        adjr2(D[np.ix_(ok, ok)], combo[ok].values)[0], adjr2(D[np.ix_(ok, ok)], (combo + after.UBERONBodyPartName.astype(str))[ok].values)[0],
        adjr2(D[np.ix_(ok, ok)], after.study[ok].values)[0], ok.sum()))

    # ---- study-pair model
    key = ["study", "NCBITaxonomy", "UBERONBodyPartName", "ChromatographyAndPhase", "Polarity"]
    A = after.copy(); A["Polarity"] = A.Polarity.fillna("unknown"); A["stratum"] = A[key].astype(str).agg("|".join, axis=1)
    dd = p.merge(A[["stratum"]], left_on="samp", right_index=True)
    ns = dd.groupby("stratum").samp.nunique(); f = dd.groupby(["stratum", "ik"]).samp.nunique().reset_index(); f = f[f.samp / f.stratum.map(ns) >= 0.5]
    sets = f.groupby("stratum").ik.agg(set); sets = sets[sets.map(len) >= 10]
    def mode(s):
        s = s.dropna(); return s.mode().iat[0] if len(s) else None
    cols = ["study", "NCBITaxonomy", "UBERONBodyPartName", "ChromatographyAndPhase", "Polarity", "MassSpectrometer", "SampleExtractionMethod", "Country"] + PAPER
    info = A.groupby("stratum")[cols].agg(mode).loc[sets.index]
    bx = before.copy(); bx["stratum"] = A.stratum; info["extr_before"] = bx.groupby("stratum").SampleExtractionMethod.agg(mode).reindex(sets.index); info["country_before"] = bx.groupby("stratum").Country.agg(mode).reindex(sets.index)
    L = list(sets.index); V = info.to_dict("records"); rows = []
    def same(a, b, c):
        x, y = a[c], b[c]
        if x is None or y is None or pd.isna(x) or pd.isna(y) or "unknown" in (x, y): return np.nan
        return float(x == y)
    C = ["NCBITaxonomy", "UBERONBodyPartName", "ChromatographyAndPhase", "Polarity", "MassSpectrometer", "extr_before", "SampleExtractionMethod", "country_before", "Country"] + PAPER
    for i in range(len(L)):
        for j in range(i + 1, len(L)):
            a, b = V[i], V[j]
            if a["study"] == b["study"]: continue
            x, y = sets.iloc[i], sets.iloc[j]
            rows.append([len(x & y) / len(x | y), abs(np.log10(len(x) / len(y)))] + [same(a, b, c) for c in C])
    P = pd.DataFrame(rows, columns=["jac", "logsize_diff"] + C); P.to_parquet(f"{W}/studypairs_filled{TAG}.parquet")
    print("\ncross-study pairs", len(P), "mean Jaccard %.3f" % P.jac.mean())
    out = []
    for c in C:
        g = P.groupby(c).jac.agg(["mean", "size"])
        if 1.0 not in g.index or 0.0 not in g.index: continue
        out.append((c, int(g["size"].sum()), g.loc[1.0, "mean"], int(g.loc[1.0, "size"]), g.loc[0.0, "mean"], g.loc[1.0, "mean"] / g.loc[0.0, "mean"]))
    o = pd.DataFrame(out, columns=["field", "pairs_with_both_known", "jac_same", "n_same", "jac_diff", "ratio"]).round(3); print(o.to_string())
    def fit(Q, cs):
        Xm = np.c_[np.ones(len(Q)), Q[cs].astype(float).values]; b, *_ = np.linalg.lstsq(Xm, Q.jac.values, rcond=None)
        r = Q.jac.values - Xm @ b; return b, 1 - (r ** 2).sum() / ((Q.jac - Q.jac.mean()) ** 2).sum()
    mods = []
    B5 = ["NCBITaxonomy", "UBERONBodyPartName", "ChromatographyAndPhase", "Polarity", "MassSpectrometer"]
    for name, cs, allc in [("before fill: pan-redu", B5, B5), ("before fill: pan-redu + extraction", B5 + ["extr_before"], B5 + ["extr_before"])]:
        Q = P.dropna(subset=allc)
        if len(Q) < 200: print("\nmodel:", name, "| too few complete pairs:", len(Q)); continue
        c2 = cs + ["logsize_diff"]; b, R2 = fit(Q, c2)
        print("\nmodel:", name, "| pairs", len(Q), "| R2 %.3f" % R2)
        for c, bb in zip(c2, b[1:]):
            u = R2 - fit(Q, [x for x in c2 if x != c])[1]; print("   %-24s coef %+.3f  unique dR2 %.4f" % (c, bb, u)); mods.append((name, len(Q), round(R2, 3), c, round(bb, 4), round(u, 4)))
    for name, cs in [("pan-redu only", ["NCBITaxonomy", "UBERONBodyPartName", "ChromatographyAndPhase", "Polarity", "MassSpectrometer"]),
                     ("+ paper fields", ["NCBITaxonomy", "UBERONBodyPartName", "ChromatographyAndPhase", "Polarity", "MassSpectrometer"] + PAPER),
                     ("+ paper fields + extraction", ["NCBITaxonomy", "UBERONBodyPartName", "ChromatographyAndPhase", "Polarity", "MassSpectrometer", "SampleExtractionMethod"] + PAPER)]:
        allc = ["NCBITaxonomy", "UBERONBodyPartName", "ChromatographyAndPhase", "Polarity", "MassSpectrometer"] + PAPER + (["SampleExtractionMethod"] if "extraction" in name else [])
        Q = P.dropna(subset=allc)
        if len(Q) < 200: print("\nmodel:", name, "| too few complete pairs:", len(Q)); continue
        c2 = cs + ["logsize_diff"]; b, R2 = fit(Q, c2)
        print("\nmodel:", name, "| pairs", len(Q), "| R2 %.3f" % R2)
        for c, bb in zip(c2, b[1:]):
            u = R2 - fit(Q, [x for x in c2 if x != c])[1]; print("   %-24s coef %+.3f  unique dR2 %.4f" % (c, bb, u)); mods.append((name, len(Q), round(R2, 3), c, round(bb, 4), round(u, 4)))
    pd.DataFrame(mods, columns=["model", "pairs", "R2", "field", "coef", "unique_dR2"]).to_csv(f"{W}/pair_model_filled{TAG}.csv", index=False)
    o.to_csv(f"{W}/pair_overlap_filled{TAG}.csv", index=False)
