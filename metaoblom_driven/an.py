import pandas as pd, numpy as np, sys
from scipy.sparse import csr_matrix
S=sys.argv[1] if len(sys.argv)>1 else __import__("os").path.dirname(__import__("os").path.abspath(__file__))
p=pd.read_parquet(f"{S}/pairs.parquet"); sub=pd.read_parquet(f"{S}/sub.parquet")
p['samp']=p.samp.str.strip('<>'); p['ik']=p.ik.str.strip('"').str[:14]; p=p.drop_duplicates()
sub=sub.set_index('samp')
sub=sub[sub.NCBITaxonomy.isin(['9606|Homo sapiens','10090|Mus musculus'])]
n=p.groupby('samp').ik.nunique(); keep=n[n>=10].index.intersection(sub.index)
p=p[p.samp.isin(keep)]; M=sub.loc[keep].copy(); M['study']=M.ATTRIBUTE_DatasetAccession
si={s:i for i,s in enumerate(keep)}; ci={c:i for i,c in enumerate(p.ik.unique())}
X=csr_matrix((np.ones(len(p)),(p.samp.map(si),p.ik.map(ci))),shape=(len(si),len(ci)))
I=(X@X.T).toarray(); d=X.sum(1).A1; D=1-I/(d[:,None]+d[None,:]-I)
print('samples',len(keep),'studies',M.study.nunique(),'compounds',len(ci))
# within-study heterogeneity
w=[]
for s,ix in M.groupby('study').indices.items():
    if len(ix)>2: w.append(D[np.ix_(ix,ix)][np.triu_indices(len(ix),1)].mean())
w=np.array(w); print('within-study mean Jaccard dist: median %.2f; studies with ~identical samples (<0.02): %d/%d'%(np.median(w),(w<0.02).sum(),len(w)))
def r2(D,lab):
    ok=pd.notna(lab); Dk=D[np.ix_(ok,ok)]**2; l=pd.factorize(lab[ok])[0]; nT=len(l)
    sst=Dk.sum()/(2*nT); ssw=0
    for g in np.unique(l):
        ix=np.where(l==g)[0]; ssw+=Dk[np.ix_(ix,ix)].sum()/(2*len(ix))
    k=len(np.unique(l)); return 1-ssw/sst, k, nT, 1-(ssw/(nT-k))/(sst/(nT-1))
M['Instrument']=M.MassSpectrometer; M['AgeBin']=pd.cut(M.AgeInYears,[0,18,45,65,120]).astype(object)
M.loc[M.NCBITaxonomy!='9606|Homo sapiens','AgeBin']=None
F=['study','DataSource','NCBITaxonomy','UBERONBodyPartName','SampleTypeSub1','ChromatographyAndPhase','Polarity','Instrument','SampleExtractionMethod','SampleCollectionMethod','YearOfAnalysis','BiologicalSex','HealthStatus','DOIDCommonName','LifeStage','AgeBin','Diet','Country','FastingStatus']
rows=[]
for org,name in [(None,'all'),('9606|Homo sapiens','human'),('10090|Mus musculus','mouse')]:
    sel=np.ones(len(M),bool) if org is None else (M.NCBITaxonomy==org).values
    Ds=D[np.ix_(sel,sel)]; Ms=M[sel]
    for f in F:
        lab=Ms[f].values
        if pd.Series(lab).nunique()<2: continue
        R,k,nT,adj=r2(Ds,lab)
        # within-study: R2 of factor nested in study vs study alone, on studies where factor varies
        nu=Ms.groupby('study')[f].nunique(); vs=nu[nu>1].index; win=np.nan; nv=len(vs); nsamp=0
        if f!='study' and nv>=2:
            s2=(Ms.study.isin(vs)&Ms[f].notna()).values; D2=Ds[np.ix_(s2,s2)]; M2=Ms[s2]; nsamp=s2.sum()
            Rs=r2(D2,M2.study.values)[3]; Rsf=r2(D2,(M2.study+'|'+M2[f].astype(str)).values)[3]
            win=(Rsf-Rs)/(1-Rs)
        rows.append((name,f,nT,k,round(R,3),round(adj,3),nv,nsamp,round(win,3)))
res=pd.DataFrame(rows,columns=['set','factor','n_samples','levels','R2','adjR2','studies_where_varies','n_within','within_study_partial_adjR2'])
res.to_csv(f"{S}/r2.csv",index=False); pd.set_option('display.width',250); print(res.to_string())
np.save(f"{S}/D.npy",D); M.to_parquet(f"{S}/M.parquet")
