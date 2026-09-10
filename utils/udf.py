from uuid import NAMESPACE_URL, uuid5
import shortuuid
from utils.config import namespaces, panredu_map

@udf(
    fun_id="https://ns.inria.fr/metaboKG/schema/function/uri_individual",
    prefix="https://ns.inria.fr/metaboKG/schema/function/prefix",
    id="https://ns.inria.fr/metaboKG/schema/function/id",
    attribut="https://ns.inria.fr/metaboKG/schema/function/attribut",
)
def uri_individual(prefix:str,id:str,attribut:str):
    return f"{prefix}{id}/{attribut}"

@udf(
    fun_id="https://ns.inria.fr/metaboKG/schema/function/safe_uri_individual",
    prefix="https://ns.inria.fr/metaboKG/schema/function/prefix",
    id="https://ns.inria.fr/metaboKG/schema/function/id",
    attribut="https://ns.inria.fr/metaboKG/schema/function/attribut",
)
def safe_uri_individual(prefix:str,id:str,attribut:str):
    """Same as uri_individual, but for ids built from free text.

    MetaboLights MAF file names and Metabolomics Workbench metabolite names
    contain spaces, '/' and ':', which produce IRIs that rdflib refuses to
    parse back. Escape them the way safe_uri does.
    """
    safe_id = ''.join(c if c.isascii() and c.isalnum() else '_' for c in id)
    return f"{prefix}{safe_id}/{attribut}"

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
