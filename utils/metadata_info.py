import pandas as pd

def read_metadata(file:str):
    df = pd.read_csv(file, sep='\t')

    print(f"Metadata dataframe has {len(df)} rows")
    print(f'Column {df.loc[0, :]}')
    print(f"SampleCollectionMethod values: {df['SampleCollectionMethod'].unique()}")
    print(f"SampleExtractionMethod values: {df['SampleExtractionMethod'].unique()}")
    print(f"InternalStandardsUsed values: {df['InternalStandardsUsed'].unique()}")

    return df

def metabolite_propagation(files: list[str]):
    all_dataframes = []
    for file in files:
        df = pd.read_csv(file, sep='\t', nrows=200)
        all_dataframes.append(df)

    df_identifications = pd.concat(all_dataframes, ignore_index=True)

    print(f"Identification df has {len(df_identifications)} rows")
    print(f'Metabolite columns {df_identifications.columns}')

    return df_identifications

def link_df (identi, metadata):
    for id in range(len(identi)):
        first_path = identi.loc[id, 'full_CCMS_path']

        massiveID =  first_path.split('/')[0] 

        sub_df = metadata[metadata['ATTRIBUTE_DatasetAccession'] == massiveID]

        print(f"{massiveID}: {len(sub_df)}")

        #sub_df.to_csv(f'metadata_{massiveID}')

if __name__ == "__main__":
    metdata_file = "/home/matthieu/Téléchargements/all_sampleinformation.tsv"
    metadata_df = read_metadata(metdata_file)

    identification_path = "/home/matthieu/Téléchargements/ProteoSAFe-MOLECULAR-LIBRARYSEARCH-V2-308b3393-download_all_identifications (2)/MOLECULAR-LIBRARYSEARCH-V2-308b3393-download_all_identifications-main.tsv"

    #id_df = metabolite_propagation([identification_path])
    
    #link_df = link_df(id_df,metadata_df)