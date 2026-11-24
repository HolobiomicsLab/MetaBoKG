"""Experimental factors declared by the submitters, per study and per sample.
MetaboLights: i_Investigation.txt (Study Factor Name/Type) + s_*.txt (Factor Value[...]) joined to files through a_*.txt.
Workbench:   <study>.json SUBJECT_SAMPLE_FACTORS (Factors + raw file name).
Samples are matched to Pan-ReDU rows on the file name (basename, no extension, lower case), else on the sample name.
Run from the repo root. Outputs: factor_study.csv (one row per study x factor), factor_sample.csv (one row per Pan-ReDU row matched)
"""
import os, re, glob, json, csv
import pandas as pd
W = os.path.dirname(os.path.abspath(__file__)); DR = "data_retriever"
EXT = r"(\.(mzml|mzxml|mzdata|raw|d|wiff|wiff2|scan|cdf|netcdf|zip|gz|tar|7z|rar|lcd|qgd|baf|tdf|imzml|ibd|xml|txt|cmp|ms|sld|uep|yep))+$"
def key(s):
    s = re.sub(r"^f\.", "", os.path.basename(str(s).replace("\\", "/")).strip().lower())
    return re.sub(EXT, "", s)

def mtbls(acc):
    d = f"{DR}/mtbls_study/{acc}"; inv = f"{d}/i_Investigation.txt"
    if not os.path.exists(inv): return None
    names, types = [], []
    for row in csv.reader(open(inv, encoding="utf-8", errors="replace"), delimiter="\t"):
        if row and row[0] == "Study Factor Name": names = [x for x in row[1:] if x]
        if row and row[0] == "Study Factor Type": types = row[1:]
    samp = {}
    for f in glob.glob(f"{d}/s_*.txt"):
        s = pd.read_csv(f, sep="\t", dtype=str, encoding_errors="replace")
        fc = [c for c in s.columns if c.startswith("Factor Value[")]
        if "Sample Name" not in s: continue
        for _, r in s.iterrows():
            samp[str(r["Sample Name"])] = {c[13:-1]: r[c] for c in fc if pd.notna(r[c]) and str(r[c]).strip()}
    files = {}
    for f in glob.glob(f"{d}/a_*.txt"):
        a = pd.read_csv(f, sep="\t", dtype=str, encoding_errors="replace")
        if "Sample Name" not in a: continue
        fc = [c for c in a.columns if "Data File" in c and "Assignment" not in c]
        for _, r in a.iterrows():
            v = samp.get(str(r["Sample Name"]))
            if v is None: continue
            for c in fc:
                if pd.notna(r[c]): files.setdefault(key(r[c]), v)
    for k, v in samp.items(): files.setdefault(key(k), v)
    return names, dict(zip(names, types)), files

def mw(acc):
    f = f"{DR}/mw_study/{acc}/{acc}.json"
    if not os.path.exists(f): return None
    txt = open(f, encoding="utf-8", errors="replace").read(); dec = json.JSONDecoder(); d = []; i = 0
    while i < len(txt):  # some files hold several JSON documents (one per analysis) one after the other
        while i < len(txt) and txt[i].isspace(): i += 1
        if i >= len(txt): break
        try: o, i = dec.raw_decode(txt, i)
        except json.JSONDecodeError: break
        d += o if isinstance(o, list) else [o]
    files, names = {}, []
    for an in d:
        for s in an.get("SUBJECT_SAMPLE_FACTORS", []):
            v = {k: x for k, x in (s.get("Factors") or {}).items() if str(x).strip() not in ("", "-")}
            for k in v:
                if k not in names: names.append(k)
            for k, x in (s.get("Additional sample data") or {}).items():
                if "file" in k.lower():
                    for part in re.split(r"[;,]\s*", str(x)): files.setdefault(key(part), v)
            files.setdefault(key(s.get("Sample ID", "")), v)
    return names, {}, files

m = pd.read_csv("mapping/csv_output/REDU/redu_metadata/pan_redu.original.csv", usecols=["ATTRIBUTE_DatasetAccession", "filename", "USI", "DataSource"], low_memory=False)
m = m[m.DataSource.isin(["MetaboLights", "Workbench"])]
st, sa = [], []
for acc, g in m.groupby("ATTRIBUTE_DatasetAccession"):
    r = mtbls(acc) if acc.startswith("MTBLS") else mw(acc)
    if r is None: continue
    names, types, files = r; hit = 0; seen = {n: set() for n in names}
    for usi, fn in zip(g.USI, g.filename):
        v = files.get(key(fn))
        if v is None: continue
        hit += 1
        for n in names:
            if n in v: seen[n].add(v[n])
        sa.append((usi, acc, json.dumps(v, ensure_ascii=False, sort_keys=True)))
    for n in names:
        st.append((acc, n, types.get(n, ""), len(g), hit, len(seen[n]), "|".join(sorted(map(str, seen[n]))[:15])))
    if not names: st.append((acc, "", "", len(g), hit, 0, ""))
S = pd.DataFrame(st, columns=["study", "factor", "factor_type", "n_redu", "n_matched", "n_levels_matched", "levels"])
S.to_csv(f"{W}/factor_study.csv", index=False)
pd.DataFrame(sa, columns=["USI", "study", "factor_values"]).to_csv(f"{W}/factor_sample.csv", index=False)
x = S.drop_duplicates("study")
print("studies", len(x), "| with factors", S[S.factor != ""].study.nunique(), "| rows", x.n_redu.sum(), "matched", x.n_matched.sum(), "| studies with 0 match", (x.n_matched == 0).sum())
