"""Fill ENVOEnvironmentBiome / ENVOEnvironmentMaterial (+ ...Index) of the filled Pan-ReDU from the paper pass
(envo/out_*.jsonl). Every value must be an ENVO class of the right kind (envo_terms.tsv, built from Ontology/envo.owl)
with the label matching the id. Only empty cells of biological samples are filled; a proposal is rejected when the
study (in the given body part) already has another value. Called at the end of apply_fill.py; can be run alone from
the repo root. Writes envo_log.csv.
"""
import os, glob, json
import pandas as pd
W = os.path.dirname(os.path.abspath(__file__))
CSV = "mapping/csv_output/REDU/redu_metadata/pan_redu.csv"; TSV = "test/data/redu_metadata.tsv"
NON_BIO = ["pool_QC", "blank_analysis", "molecular_standards"]
KIND = {"ENVOEnvironmentBiome": "is_biome", "ENVOEnvironmentMaterial": "is_material"}
SRC = ["NCBITaxonomy", "Country", "ENVOEnvironmentBiomeIndex", "ENVOEnvironmentMaterialIndex", "BiologicalSex", "LifeStage", "HealthStatus", "AgeInYears"]

def run():
    T = pd.read_csv(f"{W}/envo_terms.tsv", sep="\t", dtype=str).set_index("id")
    rows = [json.loads(l) for f in sorted(glob.glob(f"{W}/envo/out_*.jsonl")) for l in open(f) if l.strip()]
    L = pd.DataFrame(rows); L["scope_body_part"] = L.get("scope_body_part", "all"); L["scope_body_part"] = L.scope_body_part.fillna("all"); L["status"] = "ok"; L["cells_filled"] = 0
    L.loc[~L.field.isin(KIND), "status"] = "note"
    for i, r in L[L.status == "ok"].iterrows():
        if r.envo_id not in T.index: L.loc[i, "status"] = "rejected: id not in ENVO"
        elif T.label[r.envo_id] != r.value: L.loc[i, "status"] = "rejected: label does not match id"
        elif T.loc[r.envo_id, KIND[r.field]] != "1": L.loc[i, "status"] = "rejected: not a " + KIND[r.field][3:]
    ok = L[L.status == "ok"]; dup = ok.groupby(["study", "field", "scope_body_part"]).envo_id.nunique()
    for k in dup[dup > 1].index:
        L.loc[(L.study == k[0]) & (L.field == k[1]) & (L.scope_body_part == k[2]) & (L.status == "ok"), "status"] = "rejected: conflicting values"
    df = pd.read_csv(CSV, low_memory=False); orig = pd.read_csv(CSV.replace(".csv", ".original.csv"), usecols=["USI"] + list(KIND) + [k + "Index" for k in KIND], low_memory=False).set_index("USI").reindex(df.USI)
    for k in KIND:  # start again from the original ENVO columns so that a rerun does not keep stale fills
        df[k] = orig[k].values; df[k + "Index"] = orig[k + "Index"].values
    bio = ~df.SampleType.isin(NON_BIO); changes = {}
    for i, r in L[L.status == "ok"].iterrows():
        st = (df.ATTRIBUTE_DatasetAccession == r.study) & bio
        sc = st & (df.UBERONBodyPartName == r.scope_body_part) if r.scope_body_part != "all" else st
        ex = orig[r.field].values[sc.values]; ex = pd.Series(ex).dropna()
        if (ex != r.value).any(): L.loc[i, "status"] = "rejected: study already has another value"; continue
        m = sc & df[r.field].isna(); L.loc[i, "cells_filled"] = int(m.sum())
        df.loc[m, r.field] = r.value; df.loc[m, r.field + "Index"] = r.envo_id
        for u in df.USI[m]: changes.setdefault(u, {}).update({r.field: r.value, r.field + "Index": r.envo_id})
    L.to_csv(f"{W}/envo_log.csv", index=False); print(L.status.value_counts().to_string())
    print(L[L.status == "ok"].groupby("field").agg(studies=("study", "nunique"), cells=("cells_filled", "sum"), values=("value", "nunique")).to_string())
    ch = df.USI.isin(changes.keys()); df.loc[ch, "iri_source"] = df.loc[ch, SRC].apply(lambda x: "_".join(x.dropna().astype(str)), axis=1)
    df.to_csv(CSV, index=False)
    cols4 = list(KIND) + [k + "Index" for k in KIND]; orig4 = orig.fillna("missing value")
    o = dict(zip(orig4.index, orig4[cols4].values.tolist())); tmp = TSV + ".tmp"; n = 0
    with open(TSV, newline="") as fi, open(tmp, "w", newline="") as fo:
        head = fi.readline(); fo.write(head); cols = head.rstrip("\n").split("\t"); ci = {c: j for j, c in enumerate(cols)}; ui = ci["USI"]
        for line in fi:
            p = line.rstrip("\n").split("\t")
            if len(p) == len(cols) and p[ui] in o:
                for c, v in zip(cols4, o[p[ui]]): p[ci[c]] = str(v)      # back to the original ENVO values
                for c, v in changes.get(p[ui], {}).items(): p[ci[c]] = v  # then the fills
                n += p[ui] in changes; line = "\t".join(p) + "\n"
            fo.write(line)
    os.replace(tmp, TSV); print("rows changed:", len(changes), "| TSV rows changed:", n)
if __name__ == "__main__": run()
