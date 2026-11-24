"""Add 50 MassIVE/GNPS studies: query compounds for all MassIVE studies of
Pan-ReDU (<=15 samples per study x body part x LC x polarity), keep the 50
best annotated (human/mouse first), append to sub.parquet / pairs.parquet.
Run from the repo root."""
import io, os, time, requests, pandas as pd
W = os.path.dirname(os.path.abspath(__file__))
m = pd.read_parquet(f"{W}/meta.parquet")
old_sub = pd.read_parquet(f"{W}/sub.parquet"); old_p = pd.read_parquet(f"{W}/pairs.parquet")
old_sub = old_sub[old_sub.DataSource != "GNPS"]; old_p = old_p[old_p.samp.str.strip("<>").isin(old_sub.samp)]
g = m[(m.DataSource == "GNPS") & ~m.SampleType.isin(["pool_QC", "blank_analysis", "molecular_standards"])]
strata = ["ATTRIBUTE_DatasetAccession", "UBERONBodyPartName", "ChromatographyAndPhase", "Polarity"]
sub = g.groupby(strata, dropna=False, group_keys=False).apply(lambda d: d.sample(min(len(d), 15), random_state=0))
Q = """PREFIX MBS: <https://ns.inria.fr/metaboKG/schema/> PREFIX prov: <http://www.w3.org/ns/prov#> PREFIX SIO: <http://semanticscience.org/resource/SIO_> PREFIX MS: <http://purl.obolibrary.org/obo/MS_>
SELECT ?samp ?ik WHERE { GRAPH <https://ns.inria.fr/metaboKG/graph/main> { VALUES ?samp { %s }
 ?ann prov:wasDerivedFrom ?samp ; a MBS:MolecularAnnotation ; SIO:000008 ?ikn . ?ikn a MS:1002894 ; prov:value ?ik } } GROUP BY ?samp ?ik"""
out = []; ids = list(sub.samp); t = time.time()
for i in range(0, len(ids), 150):
    r = requests.post("http://localhost:8890/sparql", data={"query": Q % " ".join(f"<{x}>" for x in ids[i:i + 150])}, headers={"Accept": "text/tab-separated-values"}, timeout=600)
    r.raise_for_status(); d = pd.read_csv(io.StringIO(r.text), sep="\t"); d.columns = ["samp", "ik"]; out.append(d)
p = pd.concat(out); print("queried", len(ids), "samples in", round(time.time() - t), "s ->", len(p), "pairs")
p["s"] = p.samp.str.strip("<>"); p["k"] = p.ik.str.strip('"').str[:14]
n = p.drop_duplicates(["s", "k"]).groupby("s").k.nunique(); good = sub[sub.samp.isin(n[n >= 10].index)]
st = good.groupby("ATTRIBUTE_DatasetAccession").agg(n=("samp", "size"), tax=("NCBITaxonomy", lambda s: s.mode().iat[0] if s.notna().any() else None), stype=("SampleType", lambda s: s.mode().iat[0] if s.notna().any() else None))
st["hm"] = st.tax.isin(["9606|Homo sapiens", "10090|Mus musculus", "10088|Mus"])
print("studies with >=1 sample of >=10 compounds:", len(st), "| human/mouse:", int(st.hm.sum()))
sel = st.sort_values(["hm", "n"], ascending=False)  # all MassIVE studies with usable annotations (first pass kept the top 50)
print(sel.groupby(["hm", "stype"]).size().to_string()); sel.to_csv(f"{W}/msv_selected.csv")
sub = sub[sub.ATTRIBUTE_DatasetAccession.isin(sel.index)]; p = p[p.s.isin(sub.samp)][["samp", "ik"]]
pd.concat([old_sub, sub]).to_parquet(f"{W}/sub.parquet"); pd.concat([old_p, p]).to_parquet(f"{W}/pairs.parquet")
print("sub now", len(old_sub) + len(sub), "samples; MassIVE part:", len(sub), "samples,", sub.ATTRIBUTE_DatasetAccession.nunique(), "studies")
