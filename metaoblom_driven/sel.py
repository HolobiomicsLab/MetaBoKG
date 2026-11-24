import pandas as pd, sys, requests, io, time
S=sys.argv[1] if len(sys.argv)>1 else __import__("os").path.dirname(__import__("os").path.abspath(__file__))
m=pd.read_parquet(f"{S}/meta.parquet")
st=pd.read_csv(f"{S}/studies.csv",index_col=0)
cand=st[st.NCBITaxonomy.isin(['9606|Homo sapiens','10090|Mus musculus'])&st.UBERONBodyPartName.notna()&st.ChromatographyAndPhase.notna()]
print(len(cand))
Q="""PREFIX MBS: <https://ns.inria.fr/metaboKG/schema/> PREFIX prov: <http://www.w3.org/ns/prov#> PREFIX SIO: <http://semanticscience.org/resource/SIO_> PREFIX MS: <http://purl.obolibrary.org/obo/MS_>
SELECT ?samp ?ik WHERE { GRAPH <https://ns.inria.fr/metaboKG/graph/main> { VALUES ?samp { %s }
 ?ann prov:wasDerivedFrom ?samp ; a MBS:MolecularAnnotation ; SIO:000008 ?ikn . ?ikn a MS:1002894 ; prov:value ?ik } } GROUP BY ?samp ?ik"""
m=m[m.ATTRIBUTE_DatasetAccession.isin(cand.index)&~m.SampleType.isin(['pool_QC','blank_analysis','molecular_standards'])]
strata=['ATTRIBUTE_DatasetAccession','UBERONBodyPartName','ChromatographyAndPhase','Polarity']
sub=m.groupby(strata,dropna=False,group_keys=False).apply(lambda d:d.sample(min(len(d),15),random_state=0))
print('samples to query',len(sub)); sub.to_parquet(f"{S}/sub.parquet")
out=[];t=time.time();bad=0
ids=list(sub.samp)
for i in range(0,len(ids),150):
    q=Q%" ".join(f"<{x}>" for x in ids[i:i+150])
    r=requests.post("http://localhost:8890/sparql",data={'query':q},headers={'Accept':'text/tab-separated-values'},timeout=600)
    if r.status_code!=200: print('ERR',i,r.status_code,flush=True); bad+=1; assert bad<5; continue
    d=pd.read_csv(io.StringIO(r.text),sep="\t"); out.append(d)
    if i%1500==0: print(i,len(d),round(time.time()-t),flush=True)
p=pd.concat(out); p.columns=['samp','ik']; p.to_parquet(f"{S}/pairs.parquet"); print(len(p),p.samp.nunique(),p.ik.nunique())
