import pandas as pd, numpy as np, sys
from scipy.sparse import csr_matrix
S=sys.argv[1] if len(sys.argv)>1 else __import__("os").path.dirname(__import__("os").path.abspath(__file__))
p=pd.read_parquet(f"{S}/pairs.parquet"); sub=pd.read_parquet(f"{S}/sub.parquet").set_index('samp')
p['samp']=p.samp.str.strip('<>'); p['ik']=p.ik.str.strip('"').str[:14]; p=p.drop_duplicates()
cl=pd.read_csv(f"{S}/clusters.csv"); cl['n']=cl.cluster.map(cl.cluster.value_counts())
def adjr2(D,lab):
    D2=D**2; l=pd.factorize(lab)[0]; n=len(l); sst=D2.sum()/(2*n); ssw=0
    for g in np.unique(l):
        ix=np.where(l==g)[0]; ssw+=D2[np.ix_(ix,ix)].sum()/(2*len(ix))
    k=l.max()+1; return 1-(ssw/(n-k))/(sst/(n-1)), k
for name,studies in [('A (25 studies, RP-C18/methanol/Q Exactive)',cl[cl.n==25].study),('B (13 studies, HILIC/LTQ Orbitrap blood)',cl[cl.n==13].study)]:
    M=sub[sub.ATTRIBUTE_DatasetAccession.isin(studies)]; q=p[p.samp.isin(M.index)]
    n=q.groupby('samp').ik.nunique(); keep=n[n>=10].index; q=q[q.samp.isin(keep)]; M=M.loc[keep].copy(); M['study']=M.ATTRIBUTE_DatasetAccession
    si={s:i for i,s in enumerate(keep)}; ci={c:i for i,c in enumerate(q.ik.unique())}
    X=csr_matrix((np.ones(len(q)),(q.samp.map(si),q.ik.map(ci))),shape=(len(si),len(ci)))
    I=(X@X.T).toarray(); d=X.sum(1).A1; D=1-I/(d[:,None]+d[None,:]-I)
    print('\n#### cluster',name,'| samples',len(M),'compounds',len(ci),'median cpds/sample',int(np.median(d)))
    print(M.groupby(['NCBITaxonomy','UBERONBodyPartName']).agg(studies=('study','nunique'),samples=('study','size')).to_string())
    for f in ['study','NCBITaxonomy','UBERONBodyPartName','Polarity','MassSpectrometer','YearOfAnalysis','BiologicalSex','HealthStatus','DOIDCommonName','LifeStage','Diet']:
        ok=M[f].notna().values
        if M[f].nunique()<2: continue
        a,k=adjr2(D[np.ix_(ok,ok)],M[f][ok].values)
        nu=M[ok].groupby('study')[f].nunique(); vs=nu[nu>1].index; w=''
        if f!='study' and len(vs)>=1:
            s2=ok&M.study.isin(vs).values; Rs=adjr2(D[np.ix_(s2,s2)],M.study[s2].values)[0] if len(vs)>1 else 0
            Rsf=adjr2(D[np.ix_(s2,s2)],(M.study[s2]+'|'+M[f][s2].astype(str)).values)[0]; w='within-study partial %.3f (%d studies, %d samples)'%((Rsf-Rs)/(1-Rs),len(vs),s2.sum())
        print('  %-20s n=%4d levels=%2d adjR2=%.3f  %s'%(f,ok.sum(),k,a,w))
    # organism + body part, then study on top
    ok=M.UBERONBodyPartName.notna().values; Dk=D[np.ix_(ok,ok)]; Mk=M[ok]
    r1=adjr2(Dk,Mk.NCBITaxonomy.values)[0]; r2=adjr2(Dk,(Mk.NCBITaxonomy+Mk.UBERONBodyPartName).values)[0]; r3=adjr2(Dk,(Mk.NCBITaxonomy+Mk.UBERONBodyPartName+Mk.study).values)[0]
    print('  sequential: organism %.3f -> +body part %.3f -> +study %.3f'%(r1,r2,r3))
    # which compounds separate matrices: prevalence by body part (top groups)
    q2=q.merge(M[['UBERONBodyPartName','NCBITaxonomy']],left_on='samp',right_index=True); q2['grp']=q2.NCBITaxonomy.str.split('|').str[1]+' '+q2.UBERONBodyPartName.astype(str)
    ng=q2.groupby('grp').samp.nunique(); ng=ng[ng>=20]; pr=q2[q2.grp.isin(ng.index)].groupby(['ik','grp']).samp.nunique().unstack(fill_value=0)/ng
    core=(pr>=0.8).all(axis=1).sum(); print('  groups:',dict(ng),'| compounds in >=80%% of samples of every group: %d; in >=80%% of at least one group: %d'%(core,(pr>=0.8).any(axis=1).sum()))
    pr.to_csv(f"{S}/prev_{name[0]}.csv")
