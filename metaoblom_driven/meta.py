import pandas as pd, shortuuid
from uuid import uuid5, NAMESPACE_URL
P="https://ns.inria.fr/metaboKG/data/sample/"
df=pd.read_csv("mapping/csv_output/REDU/redu_metadata/pan_redu.csv",low_memory=False)
df["samp"]=[P+shortuuid.encode(uuid5(NAMESPACE_URL,P+u)) for u in df.USI]
df.to_parquet("%s/meta.parquet"%__import__('sys').argv[1])
print(df.shape, df.samp.nunique())
