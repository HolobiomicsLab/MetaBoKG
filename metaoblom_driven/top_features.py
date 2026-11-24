"""Structure identifiers among the 10% most intense features of each compared sample.
Intensities are read from the feature tables in data_retriever/:
  MetaboLights  MAF m_*.tsv (sample columns)                       identifiers: mapping/csv_output/MTBLS/*/mtbls_data.csv
  Workbench     <study>.json MS_METABOLITE_DATA                    identifiers: mapping/csv_output/MW/*/mw_metabolites.csv
  MassIVE/GNPS  GNPS jobs linked to the dataset (job_massive_llm.csv): FBMN quantification table, or for classical
                networking the summed precursor intensity of each cluster per file (clusterinfo)
                                                                   identifiers: mapping/csv_output/GNPS/*/gnps_data.csv
A feature is a row of the table with a non-zero intensity in the sample; the top 10% is ceil(0.1 x n) rows by intensity.
Run from the repo root. Outputs: top_features.csv (one row per sample x table), top_compounds.parquet (sample, InChIKey first block, in top 10%)
"""
import os, re, glob, json, math
import warnings; warnings.simplefilter('ignore')
import numpy as np, pandas as pd
W = os.path.dirname(os.path.abspath(__file__)); CO = "mapping/csv_output"; DR = "data_retriever"
ID = ["inchi", "inchikey", "smiles", "chebi"]
comp = pd.read_csv(f"{W}/compared_samples.csv")
has = lambda s: s.notna() & (s.astype(str).str.strip() != "")
rows = []; comps = []  # comps: (USI, InChIKey first block, in top 10%)
def count(usi, src, study, table, inten, flags, annotated, ik=None):
    """inten: Series feature -> intensity ; flags: DataFrame feature -> bool per identifier ; annotated: bool Series"""
    inten = pd.to_numeric(inten, errors="coerce"); inten = inten[inten > 0]
    if inten.empty: return
    top = inten.nlargest(math.ceil(0.1 * len(inten))).index
    if ik is not None:
        k = ik.reindex(inten.index).dropna().astype(str).str.strip().str[:14]; k = k[k.str.len() == 14]; t = set(top)
        comps.extend((usi, v, i in t) for i, v in k.items())
    r = dict(USI=usi, source=src, study=study, table=table)
    for tag, ix in (("all", inten.index), ("top", top)):
        f = flags.reindex(ix).fillna(False).astype(bool); a = annotated.reindex(ix).fillna(False).astype(bool)
        r[f"n_{tag}"] = len(ix); r[f"annot_{tag}"] = int(a.sum())
        for c in ID: r[f"{c}_{tag}"] = int(f[c].sum())
        r[f"any_{tag}"] = int(f.any(axis=1).sum()); r[f"all4_{tag}"] = int(f.all(axis=1).sum())
    rows.append(r)

# ---- MetaboLights
c = comp[comp.DataSource == "MetaboLights"]; want = set(c.USI)
for st in c.ATTRIBUTE_DatasetAccession.unique():
    for d in glob.glob(f"{CO}/MTBLS/{st}_m_*"):
        files = pd.read_csv(f"{d}/mtbls_files.csv", dtype=str); files = files[files.USI.isin(want)]
        if files.empty: continue
        data = pd.read_csv(f"{d}/mtbls_data.csv", dtype=str, low_memory=False)
        maf = pd.read_csv(data.annotation_file.iat[0], sep="\t", dtype=str, low_memory=False)
        if len(maf) != len(data): print("row mismatch", d); continue
        flags = pd.DataFrame({k: has(data[k]).values for k in ID}); ann = pd.Series(True, index=flags.index)
        for s, u in zip(files["sample"], files.USI):
            if s in maf: count(u, "MetaboLights", st, os.path.basename(d), maf[s].reset_index(drop=True), flags, ann, data.inchikey)

# ---- Workbench
def docs(path):
    txt = open(path, encoding="utf-8", errors="replace").read(); dec = json.JSONDecoder(); i = 0
    while i < len(txt):
        while i < len(txt) and txt[i].isspace(): i += 1
        if i >= len(txt): break
        try: o, i = dec.raw_decode(txt, i)
        except json.JSONDecodeError: break
        yield from (o if isinstance(o, list) else [o])
c = comp[comp.DataSource == "Workbench"]; want = set(c.USI)
for st in c.ATTRIBUTE_DatasetAccession.unique():
    files = pd.read_csv(f"{CO}/MW/{st}/mw_files.csv", dtype=str); files = files[files.USI.isin(want)]
    met = pd.read_csv(f"{CO}/MW/{st}/mw_metabolites.csv", dtype=str)
    for doc in docs(f"{DR}/mw_study/{st}/{st}.json"):
        an = doc.get("METABOLOMICS WORKBENCH", {}).get("ANALYSIS_ID"); data = (doc.get("MS_METABOLITE_DATA") or {}).get("Data")
        if not data: continue
        T = pd.DataFrame(data).drop_duplicates("Metabolite").set_index("Metabolite"); T.columns = [str(x).strip() for x in T.columns]
        m = met[met.analysis_id == an].drop_duplicates("Metabolite").set_index("Metabolite")
        flags = pd.DataFrame({"inchi": has(m.inchi), "inchikey": has(m.inchi_key), "smiles": has(m.smiles), "chebi": has(m.chebi)}); ann = pd.Series(True, index=T.index)
        for s, u in zip(files["sample"][files.analysis_id == an], files.USI[files.analysis_id == an]):
            if s in T: count(u, "Workbench", st, an, T[s], flags, ann, m.inchi_key)

# ---- MassIVE / GNPS
stem = lambda x: re.sub(r"\.(mzxml|mzml|raw|d|mgf|cdf|wiff)$", "", os.path.basename(str(x).replace("\\", "/")).strip(), flags=re.I)
c = comp[comp.DataSource == "GNPS"].copy(); c["stem"] = c.filename.map(stem)
jobs = pd.read_csv(f"{DR}/job_massive_llm.csv", dtype=str).dropna(subset=["massive_ids"])
for st, g in c.groupby("ATTRIBUTE_DatasetAccession"):
    usi = dict(zip(g.stem, g.USI))
    for _, j in jobs[jobs.massive_ids.str.contains(st)].drop_duplicates("task_id").iterrows():
        jd = f"{DR}/gnps_jobs/{j.pmid}/{j.task_id}"; ad = f"{CO}/GNPS/{j.pmid}_{j.task_id}/gnps_data.csv"
        if not os.path.isdir(jd): continue
        q = glob.glob(f"{jd}/quantification_table_reformatted/*.csv"); ci = glob.glob(f"{jd}/clusterinfo/*")
        if q:
            T = pd.read_csv(q[0], low_memory=False).set_index("row ID"); T = T[[x for x in T.columns if "Peak area" in x]]; T.columns = [stem(x.replace(" Peak area", "")) for x in T.columns]; kind = "FBMN"
        elif ci:
            k = pd.read_csv(ci[0], sep="\t", usecols=["#ClusterIdx", "#Filename", "#PrecIntensity"], low_memory=False); k["f"] = k["#Filename"].map(stem)
            k = k[k.f.isin(usi)]
            if k.empty: continue
            T = k.pivot_table(index="#ClusterIdx", columns="f", values="#PrecIntensity", aggfunc="sum", fill_value=0); kind = "MN"
        else: continue
        T = T.loc[:, ~T.columns.duplicated()]
        if os.path.exists(ad):
            a = pd.read_csv(ad, dtype=str, low_memory=False); a["k"] = pd.to_numeric(a["#Scan#"], errors="coerce"); a = a.dropna(subset=["k"]).drop_duplicates("k").set_index("k")
            flags = pd.DataFrame({"inchi": has(a.INCHI) & (a.INCHI.astype(str).str.upper() != "N/A"), "inchikey": has(a.InChIKey), "smiles": has(a.Smiles) & (a.Smiles.astype(str).str.upper() != "N/A"), "chebi": has(a.chebi) if "chebi" in a else False})
        else: flags = pd.DataFrame(columns=ID, dtype=bool); a = pd.DataFrame({"InChIKey": pd.Series(dtype=str)})
        ann = pd.Series(True, index=flags.index)
        for s in T.columns:
            if s in usi: count(usi[s], "MassIVE", st, f"{kind}:{j.task_id}", T[s], flags, ann, a.InChIKey)

R = pd.DataFrame(rows); R.to_csv(f"{W}/top_features.csv", index=False)
C = pd.DataFrame(comps, columns=["USI", "ik", "top"]).groupby(["USI", "ik"], as_index=False).top.max(); C.to_parquet(f"{W}/top_compounds.parquet")
print("sample x compound pairs", len(C), "of which in the top 10%", int(C.top.sum()))
print("compared samples", comp.DataSource.value_counts().to_dict()); print("samples with a feature table", R.groupby("source").USI.nunique().to_dict())
for tag in ("all", "top"):
    g = R.groupby("source")[[f"n_{tag}", f"annot_{tag}"] + [f"{c}_{tag}" for c in ID + ["any", "all4"]]].sum(); g.loc["all"] = g.sum()
    for c in ID + ["any", "all4"]: g[f"{c}_{tag}"] = (100 * g[f"{c}_{tag}"] / g[f"annot_{tag}"]).round(1)
    g[f"annot_share_{tag}"] = (100 * g[f"annot_{tag}"] / g[f"n_{tag}"]).round(1); print(g.to_csv())
