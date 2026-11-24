"""Add the experimental-design columns to the filled Pan-ReDU (pan_redu.csv and the raw TSV):
  Factor          names of the study factors, as declared, joined by "|"            (study level)
  FactorCategory  their categories (factor_cat.py / factor/INSTRUCTIONS.md), joined by "|" (study level)
  FactorValue     JSON {factor: level} of the sample                                 (sample level, when known)
Sources: factor_study.csv / factor_sample.csv (MetaboLights ISA-Tab, Workbench mwTab; factors.py) and
factor/out_*.jsonl (MassIVE/GNPS, read in the papers; levels per sample only through a Pan-ReDU column or a file-name rule).
Called at the end of apply_fill.py; can be run alone from the repo root. Writes factor_massive.csv.
"""
import os, re, glob, json
import pandas as pd
W = os.path.dirname(os.path.abspath(__file__))
import sys; sys.path.insert(0, W)
from factor_cat import cat
CSV = "mapping/csv_output/REDU/redu_metadata/pan_redu.csv"; TSV = "test/data/redu_metadata.tsv"
CATS = "disease treatment diet genotype species time age sex tissue environment microbiome subject technical other".split()
NEW = ["Factor", "FactorCategory", "FactorValue"]

def run():
    df = pd.read_csv(CSV, low_memory=False).drop(columns=NEW, errors="ignore")
    S = pd.read_csv(f"{W}/factor_study.csv").dropna(subset=["factor"]); S["cat"] = S.factor.map(cat)
    fac = S.groupby("study").factor.agg("|".join).to_dict(); fcat = S.groupby("study").cat.agg(lambda x: "|".join(sorted(set(x)))).to_dict()
    val = pd.read_csv(f"{W}/factor_sample.csv").set_index("USI").factor_values; val = val[val != "{}"].to_dict()
    # MassIVE: from the papers
    rows = []
    for f in sorted(glob.glob(f"{W}/factor/out_*.jsonl")):
        for l in open(f):
            if l.strip(): rows.append(json.loads(l))
    M = pd.DataFrame(rows); M["status"] = "ok"
    M.loc[M.factor == "NOTE", "status"] = "no design described in the paper"
    M.loc[(M.status == "ok") & ~M.category.isin(CATS), "status"] = "rejected: category not in list"
    M.loc[(M.status == "ok") & (M.levels.map(lambda x: len(x) if isinstance(x, list) else 0) < 2), "status"] = "rejected: single level (constant in the study)"
    M["n_samples"] = 0; M["n_with_level"] = 0; M["how"] = ""
    for acc, g in M[M.status == "ok"].groupby("study", sort=False):
        d = df[df.ATTRIBUTE_DatasetAccession == acc]; per = {u: {} for u in d.USI}
        for i, r in g.iterrows():
            lv = pd.Series(index=d.index, dtype=object)
            if isinstance(r.redu_column, str) and r.redu_column in d and d[r.redu_column].nunique() > 1:
                lv = d[r.redu_column].astype(object).where(d[r.redu_column].notna()); M.loc[i, "how"] = "redu column " + r.redu_column
            elif isinstance(r.filename_rules, dict) and r.filename_rules:
                try:
                    for level, rx in reversed(list(r.filename_rules.items())):
                        lv[d.filename.astype(str).str.contains(rx, regex=True)] = level
                    M.loc[i, "how"] = "file name rule"
                except re.error: M.loc[i, "how"] = "invalid regex"
            if lv.nunique() < 2: lv[:] = None; M.loc[i, "how"] = M.loc[i, "how"] and M.loc[i, "how"] + " (one level only: dropped)"
            M.loc[i, "n_samples"] = len(d); M.loc[i, "n_with_level"] = int(lv.notna().sum())
            for u, x in zip(d.USI, lv):
                if pd.notna(x): per[u][r.factor] = str(x)
        fac[acc] = "|".join(g.factor); fcat[acc] = "|".join(sorted(set(g.category)))
        val.update({u: json.dumps(v, ensure_ascii=False, sort_keys=True) for u, v in per.items() if v})
    M.to_csv(f"{W}/factor_massive.csv", index=False)
    df["Factor"] = df.ATTRIBUTE_DatasetAccession.map(fac); df["FactorCategory"] = df.ATTRIBUTE_DatasetAccession.map(fcat); df["FactorValue"] = df.USI.map(val)
    df.to_csv(CSV, index=False)
    print("Factor: rows", int(df.Factor.notna().sum()), "studies", df.ATTRIBUTE_DatasetAccession[df.Factor.notna()].nunique(), "| FactorValue rows", int(df.FactorValue.notna().sum()))
    print(df[df.Factor.notna()].groupby("DataSource").agg(studies=("ATTRIBUTE_DatasetAccession", "nunique"), rows=("USI", "size"), with_value=("FactorValue", "count")).to_string())
    print(M.status.value_counts().to_string())
    new = df.set_index("USI")[NEW]; new = new[new.Factor.notna()].fillna("missing value"); look = dict(zip(new.index, new.values.tolist()))
    tmp = TSV + ".tmp"
    with open(TSV, newline="") as fi, open(tmp, "w", newline="") as fo:
        cols = fi.readline().rstrip("\n").split("\t"); keep = [i for i, c in enumerate(cols) if c not in NEW]; ui = cols.index("USI"); n = len(cols)
        fo.write("\t".join([cols[i] for i in keep] + NEW) + "\n")
        for line in fi:
            p = line.rstrip("\n").split("\t")
            if len(p) != n: fo.write(line); continue
            v = look.get(p[ui], ["missing value"] * 3)
            fo.write("\t".join([p[i] for i in keep] + [str(x).replace("\t", " ").replace("\n", " ") for x in v]) + "\n")
    os.replace(tmp, TSV); print("updated", CSV, "and", TSV)
if __name__ == "__main__": run()
