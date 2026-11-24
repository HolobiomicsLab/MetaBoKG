import pandas as pd, numpy as np, sys
S=sys.argv[1] if len(sys.argv)>1 else __import__("os").path.dirname(__import__("os").path.abspath(__file__))
p=pd.read_parquet(f"{S}/pairs.parquet"); sub=pd.read_parquet(f"{S}/sub.parquet").set_index('samp')
p['samp']=p.samp.str.strip('<>'); p['ik']=p.ik.str.strip('"').str[:14]; p=p.drop_duplicates()
sub=sub[sub.NCBITaxonomy.isin(['9606|Homo sapiens','10090|Mus musculus'])]
key=['ATTRIBUTE_DatasetAccession','NCBITaxonomy','UBERONBodyPartName','ChromatographyAndPhase','Polarity']
sub['Polarity']=sub.Polarity.fillna('unknown')
sub['stratum']=sub[key].astype(str).agg('|'.join,axis=1)
d=p.merge(sub[['stratum']],left_on='samp',right_index=True)
ns=d.groupby('stratum').samp.nunique(); f=d.groupby(['stratum','ik']).samp.nunique().reset_index(); f['fr']=f.samp/f.stratum.map(ns)
f=f[f.fr>=0.5]; sets=f.groupby('stratum').ik.agg(set); sets=sets[sets.map(len)>=10]
info=sub.drop_duplicates('stratum').set_index('stratum').loc[sets.index]
def mode(s):
    s=s.dropna(); return s.mode().iat[0] if len(s) else None
ext=sub.groupby('stratum').agg(extr=('SampleExtractionMethod',mode),inst=('MassSpectrometer',mode)).loc[sets.index]
info=info.assign(extr=ext.extr,inst=ext.inst); info['size']=sets.map(len)
info[key+['DataSource','extr','inst','size']].to_csv(f"{S}/strata.csv")
print('strata',len(sets),'studies',info.ATTRIBUTE_DatasetAccession.nunique())
L=list(sets.index); rows=[]
for i in range(len(L)):
    a=sets.iloc[i]; A=info.iloc[i]
    for j in range(i+1,len(L)):
        B=info.iloc[j]
        if A.ATTRIBUTE_DatasetAccession==B.ATTRIBUTE_DatasetAccession: continue
        b=sets.iloc[j]; inter=len(a&b)
        rows.append((L[i],L[j],inter/len(a|b),inter/min(len(a),len(b)),A.NCBITaxonomy==B.NCBITaxonomy,A.UBERONBodyPartName==B.UBERONBodyPartName,A.ChromatographyAndPhase==B.ChromatographyAndPhase,
          A.Polarity==B.Polarity if 'unknown' not in (A.Polarity,B.Polarity) else np.nan, A.inst==B.inst, A.DataSource==B.DataSource,
          (A.extr==B.extr) if pd.notna(A.extr) and pd.notna(B.extr) else np.nan, abs(np.log10(len(a)/len(b)))))
P=pd.DataFrame(rows,columns=['a','b','jac','overlap','organism','bodypart','chrom','polarity','instrument','repo','extraction','logsize_diff'])
P.to_parquet(f"{S}/studypairs.parquet"); print('cross-study pairs',len(P),'mean jaccard',P.jac.mean().round(4))
for c in ['organism','bodypart','chrom','polarity','instrument','repo','extraction']:
    g=P.groupby(c).jac.agg(['mean','median','size']); print(c, 'same: %.3f (n=%d)  diff: %.3f (n=%d)  ratio %.1f'%(g.loc[True,'mean'],g.loc[True,'size'],g.loc[False,'mean'],g.loc[False,'size'],g.loc[True,'mean']/g.loc[False,'mean']))
import statsmodels.api as sm
for cols in [['organism','bodypart','chrom','polarity','instrument','repo'],['organism','bodypart','chrom','polarity','instrument','repo','extraction']]:
    Q=P.dropna(subset=cols); Xm=sm.add_constant(Q[cols+['logsize_diff']].astype(float)); m=sm.OLS(Q.jac,Xm).fit()
    print(len(Q),'R2',round(m.rsquared,3)); print(m.params.round(4).to_string())
    full=m.rsquared
    for c in cols: print('  drop',c,'ΔR2',round(full-sm.OLS(Q.jac,Xm.drop(columns=c)).fit().rsquared,4))
c=P.organism&P.bodypart&P.chrom&(P.polarity==True)
print('fully matched pairs',c.sum(),'mean jac',P[c].jac.mean().round(3),'quantiles',P[c].jac.quantile([.1,.5,.9]).round(3).tolist(),'| unmatched mean',P[~c].jac.mean().round(3))
