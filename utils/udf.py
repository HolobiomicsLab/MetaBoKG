from urllib.parse import quote
from uuid import NAMESPACE_URL, uuid4, uuid5
import shortuuid
#from test.rml_fno import udf
from utils.config import namespaces, panredu_map
#from hashlib import md5

# udf_dict = {}
# def udf(fun_id, **params):
#     def wrapper(funct):
#         udf_dict[fun_id] = {}
#         udf_dict[fun_id]['function'] = funct
#         udf_dict[fun_id]['parameters'] = params
#         return funct
#     return wrapper

# @udf(
#     fun_id="https://ns.inria.fr/metaboKG/schema/function/encode_uri",
#     data="https://ns.inria.fr/metaboKG/schema/function/data",
# )
# def encode_uri(data:str):
#     """Create URIs by appending URL-encoded values to base URL."""
#     return 'http://'+quote(data[7:], encoding='utf-8')

# @udf(
#     fun_id="https://ns.inria.fr/metaboKG/schema/function/hashMd5Iri",
#     prefix="https://ns.inria.fr/metaboKG/schema/function/prefix",
#     data="https://ns.inria.fr/metaboKG/schema/function/data",
# )
# def hash_md5_iri(prefix:str, data:str):
#     return prefix+md5(data.encode()).hexdigest()

# @udf(
#     fun_id="https://ns.inria.fr/metaboKG/schema/function/safe_uri_random",
#     prefix="https://ns.inria.fr/metaboKG/schema/function/prefix",
# )
# def safe_uri_random(prefix:str):
#     return prefix + str(uuid4())

@udf(
    fun_id="https://ns.inria.fr/metaboKG/schema/function/uri_individual",
    prefix="https://ns.inria.fr/metaboKG/schema/function/prefix",
    id="https://ns.inria.fr/metaboKG/schema/function/id",
    attribut="https://ns.inria.fr/metaboKG/schema/function/attribut",
)
def uri_individual(prefix:str,id:str,attribut:str):
    return f"{prefix}{id}/{attribut}"

@udf(
    fun_id="https://ns.inria.fr/metaboKG/schema/function/safe_uri",
    prefix="https://ns.inria.fr/metaboKG/schema/function/prefix",
    frag="https://ns.inria.fr/metaboKG/schema/function/frag",
)
def safe_uri(prefix:str,frag:str):
    return prefix + ''.join(c if c.isascii() and c.isalnum() else '_' for c in frag)

@udf(
    fun_id="https://ns.inria.fr/metaboKG/schema/function/shortuuid_uri",
    prefix="https://ns.inria.fr/metaboKG/schema/function/prefix",
    frag="https://ns.inria.fr/metaboKG/schema/function/frag",
)
def shortuuid_uri(prefix:str, frag:str):
    digest = uuid5(NAMESPACE_URL, f"{prefix}{frag}")
    return prefix + shortuuid.encode(digest)



@udf(
    fun_id="https://ns.inria.fr/metaboKG/schema/function/prefix_solver",
    uri="http://users.ugent.be/~bjdmeest/function/grel.ttl#valueParameter",
)
def prefix_solver(uri:str):
    #print(f'{uri=}')
    base, frag = uri.split(':')
    return namespaces[base] + frag

@udf(
    fun_id="https://ns.inria.fr/metaboKG/schema/function/pan_mapping",
    value="https://ns.inria.fr/metaboKG/schema/function/value",
    column="https://ns.inria.fr/metaboKG/schema/function/column",
)
def pan_mapping(value:str |list[str],column:str):
    # print(f'{column=} {value=}')

    

    if column == 'IonizationSource' and (value == 'Positive' or value == 'Negative' or value == "positive" or value == "negative"):
        pass
        #return None

    # print(f'{column=} {value=}')

    if isinstance(value, list):
        r = [panredu_map[column][v] for v in value]
    else:
        value = value.strip()
        if column == 'IonMode':
            if value == 'EI':
                return None
            if '-' in value:
                value = value.split('-')[0]
            
            value = value.capitalize()
        r = panredu_map[column][value]
    return r
