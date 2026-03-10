from urllib.parse import quote
from utils.config import namespaces

@udf(
    fun_id="http://metaboKG.com/schema/function/encode_uri",
    uri="http://users.ugent.be/~bjdmeest/function/grel.ttl#valueParameter",
)
def encode_uri(uri:str):
    """Create URIs by appending URL-encoded values to base URL."""
    return 'http://'+quote(uri[7:], encoding='utf-8')

@udf(
    fun_id="http://metaboKG.com/schema/function/prefix_solver",
    uri="http://users.ugent.be/~bjdmeest/function/grel.ttl#valueParameter",
)
def prefix_solver(uri:str):
    if uri:
        for key,value in namespaces.items():
            if key in uri:
                frag = uri.split(':')[1]
                return value + frag
        print(f'Error no namespace idnetified in {uri}')