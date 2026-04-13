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

    #no_organism = df[df['NCBITaxonomy'].isna()]
    #no_organism.to_csv('no_organism.csv',index=False)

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

        upload_mappings = []
        xml_file = f'{folder}params.xml'
        tree = ET.parse(xml_file)
        root = tree.getroot()
        for param in root.findall('parameter'):
            if param.get('name') == 'upload_file_mapping':
                upload_mappings.append(param.text)
        
        data = []
        for mapping in upload_mappings:
            local_file, full_path = mapping.split('|')
            
            match = re.search(r'(MSV\d+)', full_path)
            if match:
                massive_id = match.group(1)
                #filename = full_path
                data.append({'MASSIVEID': massive_id, 'local_file':local_file})
    
        params_df = pd.DataFrame(data)

        df_identifications = pd.merge(df,params_df, on='local_file')
        all_dataframes.append(df_identifications)

    df = pd.concat(all_dataframes)
    return df

def link_df (identi, metadata):
    for id in range(len(identi)):
        first_path = identi.loc[id, 'full_CCMS_path']

        massiveID =  first_path.split('/')[0] 

        sub_df = metadata[metadata['ATTRIBUTE_DatasetAccession'] == massiveID]

        print(f"{massiveID}: {len(sub_df)}")

        #sub_df.to_csv(f'metadata_{massiveID}')

def compare_csv_files(
    files: list[str]
) -> dict:
    """
    Read multiple CSV files and report column differences.

    Two kinds of differences are detected:

    * **Structural** – a column exists in some files but not others.
    * **Value** – a column is present in every file but its set of unique
      values, or the number of rows, differs across files.

    Parameters
    ----------
    files : list[str]
        Paths to the CSV files to compare.

    Returns
    -------
    dict with keys:
        ``"dataframes"``
            Mapping ``{file_path: pd.DataFrame}`` for all loaded files.
        ``"structural_diff"``
            Mapping ``{column: {"present": [...], "absent": [...]}}`` for
            columns that do not appear in every file.
        ``"value_diff"``
            Mapping ``{column: {file_path: {"n_rows": int, "unique_values": set}}}``
            for columns present in all files where the unique values or row
            counts differ.
        ``"identical"``
            List of column names present in every file with identical unique
            values (and equal row counts).
    """
    if len(files) < 2:
        raise ValueError("At least two files are required for comparison.")

    # ------------------------------------------------------------------
    # 1. Load all files
    # ------------------------------------------------------------------
    dataframes: dict[str, pd.DataFrame] = {}
    for path in files:
        print(f"Loading '{path}'...")
        dataframes[path] = pd.read_csv(path,sep=',')
        print(f"  Loaded '{path}': {dataframes[path].shape[0]} rows × {dataframes[path].shape[1]} columns")

    all_columns: set[str] = set().union(*(df.columns for df in dataframes.values()))
    common_columns: set[str] = set.intersection(*(set(df.columns) for df in dataframes.values()))

    # ------------------------------------------------------------------
    # 2. Structural differences (column presence)
    # ------------------------------------------------------------------
    structural_diff: dict[str, dict] = {}
    for col in sorted(all_columns - common_columns):
        present = [p for p, df in dataframes.items() if col in df.columns]
        absent = [p for p, df in dataframes.items() if col not in df.columns]
        structural_diff[col] = {"present": present, "absent": absent}

    # ------------------------------------------------------------------
    # 3. Value differences among common columns
    # ------------------------------------------------------------------
    value_diff: dict[str, dict] = {}
    identical: list[str] = []

    for col in sorted(common_columns):
        col_info: dict[str, dict] = {}
        for path, df in dataframes.items():
            col_info[path] = {
                "n_rows": len(df),
                "unique_values": set(df[col].dropna().unique()),
            }

        # Check whether all files share the same unique values AND row count
        first = next(iter(col_info.values()))
        differs = any(
            info["unique_values"] != first["unique_values"]
            or info["n_rows"] != first["n_rows"]
            for info in col_info.values()
        )
        if differs:
            value_diff[col] = col_info
        else:
            identical.append(col)

    # ------------------------------------------------------------------
    # 4. Summary report
    # ------------------------------------------------------------------
    print(f"\n{'='*60}")
    print(f"Compared {len(files)} file(s) | {len(all_columns)} total columns")
    print(f"{'='*60}")

    if structural_diff:
        print(f"\n[STRUCTURAL] {len(structural_diff)} column(s) missing in at least one file:")
        for col, info in structural_diff.items():
            absent_names = ", ".join(info["absent"])
            print(f"  '{col}' — absent in: {absent_names}")
    else:
        print("\n[STRUCTURAL] All files share the same column names.")

    if value_diff:
        print(f"\n[VALUE DIFF] {len(value_diff)} common column(s) differ across files:")
        for col, info in value_diff.items():
            row_counts = {p: v["n_rows"] for p, v in info.items()}
            n_unique = {p: len(v["unique_values"]) for p, v in info.items()}
            unique_counts_str = ", ".join(f"'{p}': {n}" for p, n in n_unique.items())
            row_counts_str = ", ".join(f"'{p}': {n}" for p, n in row_counts.items())
            print(f"  '{col}'")
            print(f"      rows        → {row_counts_str}")
            print(f"      unique vals → {unique_counts_str}")
    else:
        print("\n[VALUE DIFF] No value differences in common columns.")

    print(f"\n[IDENTICAL]  {len(identical)} column(s) are identical across all files.")
    print(f"{'='*60}\n")

    return {
        "dataframes": dataframes,
        "structural_diff": structural_diff,
        "value_diff": value_diff,
        "identical": identical,
    }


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
    # metadata_df = read_metadata(metdata_file)

    #missing_df = count_missing_values(metadata_df, output_file="missing_values.csv")
    #print(missing_df.to_string(index=False))

    # identification_path = "test/data/ProteoSAFe-MOLECULAR-LIBRARYSEARCH-V2-308b3393-download_all_identifications/"

    folder = '/media/matthieu/Philips/gnps_jobs/41695706/500b1aa4a504494bb6c9092068ed60d2'
    files = [f'{folder}/quantification_table_reformatted/0babbf999ed949f9bc1154b051d7f0e2.csv', f'{folder}/quantification_table/quantification_table-00000.csv']
    compare_csv_files(files)

    #id_df = metabolite_propagation([identification_path])

    #summary = 'data_retriever/papers_summary_FBMN.csv'
    #metadata_df = read_summary(summary,metadata_df,id_df)

    
    #link_df = link_df(id_df,metadata_df)