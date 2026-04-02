from urllib.parse import quote
from utils.config import namespaces, panredu_map
from hashlib import md5

@udf(
    fun_id="http://metaboKG.com/schema/function/encode_uri",
    data="http://metaboKG.com/schema/function/data",
)
def encode_uri(data:str):
    """Create URIs by appending URL-encoded values to base URL."""
    return 'http://'+quote(data[7:], encoding='utf-8')

@udf(
    fun_id="http://metaboKG.com/schema/function/hashMd5Iri",
    prefix="http://metaboKG.com/schema/function/prefix",
    data="http://metaboKG.com/schema/function/data",
)
def hash_md5_iri(prefix:str, data:str):
    return prefix+md5(data.encode()).hexdigest()

@udf(
    fun_id="http://metaboKG.com/schema/function/safe_uri",
    prefix="http://metaboKG.com/schema/function/prefix",
    frag="http://metaboKG.com/schema/function/frag",
)
def safe_uri(prefix:str,frag:str):
    if prefix == 'http://metaboKG.com/schema/class/sampletype_sub_':
        print(f'frag = {frag} | {"".join(c if c.isascii() and c.isalnum() else "_" for c in frag)}')
    return prefix + ''.join(c if c.isascii() and c.isalnum() else '_' for c in frag)

@udf(
    fun_id="http://metaboKG.com/schema/function/prefix_solver",
    uri="http://users.ugent.be/~bjdmeest/function/grel.ttl#valueParameter",
)
def prefix_solver(uri:str):
    base, frag = uri.split(':')
    return namespaces[base] + frag

@udf(
    fun_id="http://metaboKG.com/schema/function/pan_mapping",
    value="http://metaboKG.com/schema/function/value",
    column="http://metaboKG.com/schema/function/column",
)
def pan_mapping(value:str,column:str):
    r = panredu_map[column][value]
    return r