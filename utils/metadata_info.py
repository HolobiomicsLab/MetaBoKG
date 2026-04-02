import pandas as pd
import xml.etree.ElementTree as ET
import re

def read_metadata(file: str, check_variation_by: str | list[str] | None = None):
    """
    Read a metadata TSV file into a DataFrame.

    Parameters
    ----------
    file : str
        Path to the tab-separated metadata file.
    check_variation_by : str | list[str] | None
        Column name(s) to use as the grouping key. When provided, the function
        reports, for every other column, whether its values are constant or
        change across rows that share the same value(s) of the reference
        column(s).

    Returns
    -------
    pd.DataFrame
        The full metadata dataframe.
    """
    df = pd.read_csv(file, sep='\t',na_values='missing value')

    #df.dropna(axis=1,how='all',inplace=True)

    print(f"Metadata dataframe has {len(df.groupby('ATTRIBUTE_DatasetAccession'))} studies and {len(df)} files")
    #print(f'Column {df.loc[0, :]}')

    for col in ['IonizationSourceAndPolarity']:
        print(f"{col} values: {df[col].unique()}")


    #df[df['IonizationSourceAndPolarity'] == 'electrospray ionization (alternating)'].to_csv('alternating_ionization.csv', index=False)

    # no_organism = df[df['NCBITaxonomy'] == 'missing value' && df['NCBITaxonomy'] == 'missing value']
    # no_organism.to_csv('no_organism.csv',index=False)

    if check_variation_by is not None:
        group_cols = [check_variation_by] if isinstance(check_variation_by, str) else list(check_variation_by)

        missing = [c for c in group_cols if c not in df.columns]
        if missing:
            raise ValueError(f"check_variation_by column(s) not found in dataframe: {missing}")

        columns_to_check = [c for c in df.columns if c not in group_cols]
        grouped = df.groupby(group_cols)

        nunique = grouped[columns_to_check].nunique()
        varying_cols = [(col, int((nunique[col] > 1).sum())) for col in columns_to_check if nunique[col].max() > 1]
        constant_cols = [col for col in columns_to_check if nunique[col].max() <= 1]

        biome_col = 'SampleType'
        if biome_col in columns_to_check:
            varying_groups = nunique[biome_col][nunique[biome_col] > 1].index
            print(f"{varying_groups=}")
            if len(varying_groups) > 0:
                out_path = f'{biome_col}_varying_groups.csv'
                grouped.get_group(varying_groups[0]).to_csv(out_path,index=False)
                #df[df[group_cols[0]].isin(varying_groups) if len(group_cols) == 1
                #   else df[group_cols].apply(tuple, axis=1).isin(set(varying_groups.tolist()))
                #   ].groupby(group_cols).first().reset_index().to_csv(out_path, index=False)
                print(f"Saved first occurrence of {len(varying_groups)} groups where '{biome_col}' is not unique to '{out_path}'")

        print(f"\n--- Variation report grouped by {group_cols} ---")
        print(f"\nColumns that VARY within at least one group ({len(varying_cols)}):")
        for col, n in sorted(varying_cols, key=lambda x: -x[1]):
            print(f"    {col}: changes in {n} group(s)")

        print(f"\nColumns that are CONSTANT within every group ({len(constant_cols)}):")
        for col in constant_cols:
            print(f"    {col}")
        print("---")

    return df
    #df.loc[1000:2000,:].to_csv('metadata_part_0.csv', index=False)

    
    
    

    print('Column with data:')
    for col in df.columns:
        if len(df[col].unique()) > 1:
            print(f'    {col}')
    
    return

    group_col = ['filename']
    columns_to_check = [col for col in df.columns if col != group_col]

    grouped = df.groupby(group_col)

    for col in columns_to_check:
        nunique_per_group = grouped[col].transform('nunique')
        
        mask = (nunique_per_group < 3) & (nunique_per_group > 0)
        
        if mask.all():
            groups_with_variation = df.loc[mask, group_col].unique()
            print(f"Study col {col}: {len(groups_with_variation)} groups have 2 unique values")
    return
    grouped = df.groupby(['ATTRIBUTE_DatasetAccession'])

    for col in df.columns:
        # Check if values are constant within each group
        #nunique = grouped[col].nunique()

        groups_with_variation = grouped.filter(lambda x: x[col].nunique() < 3)
        if len(groups_with_variation) > 1:
            print(f'study col {col=}')
        #groups_with_variation.to_csv(f'metadata_part_{col}.csv', index=False)
        """if len(nunique) > 1:
            grouped[nunique.index].to_csv('metadata_part_0.csv',index=False)
            break"""

            #print(f'{col=} non unique for dataset {nunique.index}')

    

    return df

def read_summary(file:str,metadata_df,id_df):
    summary_df = pd.read_csv(file, nrows=10)
    #summary_df = summary_df[['massive_datasets']]
    summary_df.dropna(inplace=True,subset=['massive_datasets', 'gnps_urls'])
    summary_df.drop(['authors','journal','year','doi','pmcid','abstract'], axis=1,inplace=True)
    summary_df['massive_datasets'] = summary_df['massive_datasets'].str.split(' | ')
    summary_df = summary_df.explode('massive_datasets')

    print(f'len summary {len(summary_df)}')

    id_df = id_df.rename({'MASSIVEID':'massive_datasets'})
    id_df['title'] = 'identification_part_0'
    print(f'len id_df {len(id_df)}')
    #summary_df = pd.concat([summary_df,id_df], ignore_index=True)
    #print(f'len summary {len(summary_df)}')
    

    id_df['filepath'] = id_df['full_CCMS_path'].str.split('/').str[1:].str.join('/')
    print(f'id_df data {id_df.loc[0, :]}')

    md_sub = metadata_df[['ATTRIBUTE_DatasetAccession','filename']]

    metadata_df['filepath'] = metadata_df['USI'].str.split(':').str[2]

    print(f'metadata_df {metadata_df.loc[0, :]}')

    merge_df = pd.merge(id_df, metadata_df, on="filepath")

    merge_df.sort_values(by='ATTRIBUTE_DatasetAccession', inplace=True)
    print(f'{len(merge_df)=}')
    
    merge_df.to_csv('merge.csv', index=False)

def metabolite_propagation(folders: list[str]):
    all_dataframes = []
    for folder in folders:
        file = f'{folder}MOLECULAR-LIBRARYSEARCH-V2-308b3393-download_all_identifications-main.tsv'
        df = pd.read_csv(file, sep='\t')

        print(f'Lentgth metabolite propagation {len(df)}')

        df['local_file'] = df['SpectrumFile'].str.replace('temp/','', regex=False)

        #mzXML_ex = df[df['full_CCMS_path'] == 'MSV000078552/ccms_peak/Bacillus/Bacillus_GP24.mzXML']
        #print(f'Bacillus_GP24.mzXML {len(mzXML_ex)} hits')
        #df['filename'] = df['filename'].str.split('/').str[-2:].str.join('/')

        #print(f'MP data {df.loc[0, :]}')
        #all_dataframes.append(df)

        #df_identifications = pd.concat(all_dataframes, ignore_index=True)

        #print(f"Identification df has {len(df_identifications)} rows")
        #print(f'Metabolite columns {df_identifications.columns}')

        upload_mappings = []
        xml_file = f'{folder}params.xml'
        tree = ET.parse(xml_file)
        root = tree.getroot()
        for param in root.findall('parameter'):
            if param.get('name') == 'upload_file_mapping':
                upload_mappings.append(param.text)
        
        # Extract MASSIVEID and filename from each mapping
        data = []
        for mapping in upload_mappings:
            # Split the mapping into local filename and full path
            local_file, full_path = mapping.split('|')
            
            # Extract MASSIVEID from the full path
            # Pattern: MSVXXXXX/...
            match = re.search(r'(MSV\d+)', full_path)
            if match:
                massive_id = match.group(1)
                #filename = full_path
                data.append({'MASSIVEID': massive_id, 'local_file':local_file})
    
        # Create DataFrame
        params_df = pd.DataFrame(data)

        df_identifications = pd.merge(df,params_df, on='local_file')
        all_dataframes.append(df_identifications)
    df = pd.concat(all_dataframes)
    return df

    #return df_identifications

def link_df (identi, metadata):
    for id in range(len(identi)):
        first_path = identi.loc[id, 'full_CCMS_path']

        massiveID =  first_path.split('/')[0] 

        sub_df = metadata[metadata['ATTRIBUTE_DatasetAccession'] == massiveID]

        print(f"{massiveID}: {len(sub_df)}")

        #sub_df.to_csv(f'metadata_{massiveID}')

def count_missing_values(df: pd.DataFrame, output_file: str = "missing_values.csv") -> pd.DataFrame:
    """
    Count missing values across all columns in a dataframe.
    Counts both NaN values and the literal string 'missing value'.

    Parameters
    ----------
    df : pd.DataFrame
        The metadata dataframe to analyse.
    output_file : str
        Path of the CSV file to save the results to.

    Returns
    -------
    pd.DataFrame
        A dataframe with columns ['column', 'nan_count', 'missing_value_string_count', 'total_missing', 'missing_pct'].
    """
    total_rows = len(df)
    records = []
    for col in df.columns:
        nan_count = int(df[col].isna().sum())
        mv_string_count = int((df[col] == "missing value").sum())
        total_missing = nan_count + mv_string_count
        missing_pct = round(total_missing / total_rows * 100, 2) if total_rows > 0 else 0.0
        records.append({
            "column": col,
            "nan_count": nan_count,
            "missing_value_string_count": mv_string_count,
            "total_missing": total_missing,
            "missing_pct": missing_pct,
        })

    missing_df = pd.DataFrame(records)
    missing_df.sort_values("total_missing", ascending=False, inplace=True)
    missing_df.to_csv(output_file, index=False)
    print(f"Missing values summary saved to '{output_file}'")
    return missing_df


if __name__ == "__main__":
    metdata_file = "test/data/redu_metadata.tsv"
    metadata_df = read_metadata(metdata_file)

    #missing_df = count_missing_values(metadata_df, output_file="missing_values.csv")
    #print(missing_df.to_string(index=False))

    identification_path = "test/data/ProteoSAFe-MOLECULAR-LIBRARYSEARCH-V2-308b3393-download_all_identifications/"

    #id_df = metabolite_propagation([identification_path])

    #summary = 'data_retriever/papers_summary_FBMN.csv'
    #metadata_df = read_summary(summary,metadata_df,id_df)

    
    #link_df = link_df(id_df,metadata_df)