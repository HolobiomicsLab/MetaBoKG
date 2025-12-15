import pandas as pd


def get_files_details(file_path):
    return file_path.split('/')[-1].split('.')


def format_params(params, map_accession, map_cvParam):
    accession = params.attrib['accession']
    if accession in map_accession:
        ttl_cvParam = map_cvParam[map_accession[accession]]
        if 'choose' in ttl_cvParam:
            value = ttl_cvParam['choose'][params.attrib['value']]
        else:
            value = params.attrib[ttl_cvParam['value']]
            value = value.replace('MS:', '')
        return ttl_cvParam['prop'], value
    else:
        print(accession, 'not in map accession')


def get_ms_level_uri():
    specData = 'http://metaboKG.com/data/spectrum/'
    ms_level_mapping = {
        1: f'{specData}ms_level_1',
        2: f'{specData}ms_level_2'
    }
    return ms_level_mapping


def get_sources(s_g):
    query = """
        prefix prop: <http://metaboKG.com/schema/property/>
        SELECT ?label ?id
        WHERE {
            ?a  rdfs:label ?label;
                prop:fileID ?id .
        }"""

    res = s_g.query(query)
    res = {'label': [str(row.label) for row in res],
           'id': [int(row.id) for row in res]}

    if len(res['label']) == 0:
        return res, -1
    return res, max(res['id'])


def link_sources(s_g, df,only_new=False):
    res, max_id = get_sources(s_g)
    res = pd.DataFrame.from_dict(res)

    df['not_exist'] = df['fileName'].isin(res['label']).map({True: None, False: 'not'})
    # print(df)
    if only_new:
        df = df.dropna(subset=['not_exist'])
    # df = df.dropna(subset=['not_exist'])
    df['fileFormat'] = '1001062'  # TODO to change for extension
    df['fileID'] = list(range(max_id + 1, max_id + len(df['fileName']) + 1))
    df['filePath'] = None
    df['originalFileName'] = df['fileName']
    df['fileExt'] = df['fileName'].str.extract(r'\.([^.]+)$')
    df['fileName'] = df["fileName"].str.replace(r'\.[^.]+$', '', regex=True)


    return df

#def link_MS2_MS1(df,file):

