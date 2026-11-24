"""Share of molecular annotations that carry an InChI, an InChIKey, a SMILES or a ChEBI class, for the samples of
the analysis (sub.parquet). A structure counts when its node has a non-empty prov:value (GNPS library nodes can be empty).
Run from the repo root. Output: annot_coverage.csv (one row per sample)"""
import os, io, time, requests, pandas as pd
W = os.path.dirname(os.path.abspath(__file__))
Q = """PREFIX MBS: <https://ns.inria.fr/metaboKG/schema/> PREFIX prov: <http://www.w3.org/ns/prov#> PREFIX SIO: <http://semanticscience.org/resource/SIO_> PREFIX MS: <http://purl.obolibrary.org/obo/MS_>
SELECT ?samp (COUNT(*) AS ?n) (SUM(?i) AS ?n_inchi) (SUM(?k) AS ?n_inchikey) (SUM(?s) AS ?n_smiles) (SUM(?c) AS ?n_chebi) (SUM(IF(?i+?k+?s+?c > 0, 1, 0)) AS ?n_any) (SUM(IF(?i+?k+?s+?c = 4, 1, 0)) AS ?n_all4) WHERE {
 { SELECT ?samp ?ann (MAX(IF(?t = MS:1003403, 1, 0)) AS ?i) (MAX(IF(?t = MS:1002894, 1, 0)) AS ?k) (MAX(IF(?t = MS:1000868, 1, 0)) AS ?s) (MAX(IF(?t = MS:0000000, 1, 0)) AS ?c)
   WHERE { GRAPH <https://ns.inria.fr/metaboKG/graph/main> { VALUES ?samp { %s }
     ?ann prov:wasDerivedFrom ?samp ; a MBS:MolecularAnnotation .
     OPTIONAL { { ?ann SIO:000008 ?o . ?o a ?t ; prov:value ?v . FILTER(?t IN (MS:1003403, MS:1002894, MS:1000868) && STRLEN(STR(?v)) > 0) }
                UNION { ?ann SIO:000008 ?o . FILTER(STRSTARTS(STR(?o), "http://purl.obolibrary.org/obo/CHEBI_")) BIND(MS:0000000 AS ?t) } } } }
   GROUP BY ?samp ?ann } } GROUP BY ?samp"""
if __name__ == "__main__":
    sub = pd.read_parquet(f"{W}/sub.parquet"); ids = list(sub.samp); out = []; t = time.time()
    for i in range(0, len(ids), 100):
        r = requests.post("http://localhost:8890/sparql", data={"query": Q % " ".join(f"<{x}>" for x in ids[i:i + 100])}, headers={"Accept": "text/tab-separated-values"}, timeout=900)
        if r.status_code != 200: print("ERR", i, r.status_code, r.text[:200], flush=True); continue
        out.append(pd.read_csv(io.StringIO(r.text), sep="\t"))
        if i % 1000 == 0: print(i, round(time.time() - t), flush=True)
    d = pd.concat(out); d.columns = [c.strip('"?') for c in d.columns]; d["samp"] = d.samp.str.strip("<>")
    d.merge(sub[["samp", "ATTRIBUTE_DatasetAccession", "DataSource"]], on="samp").to_csv(f"{W}/annot_coverage.csv", index=False)
