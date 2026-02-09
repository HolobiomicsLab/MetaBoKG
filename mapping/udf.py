from urllib.parse import quote

@udf(
    fun_id="http://metaboKG.com/schema/function/encode_uri",
    uri="http://users.ugent.be/~bjdmeest/function/grel.ttl#valueParameter",
)
def create_uri_with_value(uri:str):
    """Create URIs by appending URL-encoded values to base URL."""
    #print(f"Encoding URI: {uri[7:]}")
    return 'http://'+quote(uri[7:], encoding='utf-8')