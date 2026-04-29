from pathlib import Path
import re

import pandas as pd
from fuzzywuzzy import fuzz

import pandas as pd
import matplotlib.pyplot as plt

def fuzzy_distance(doc) -> list[str]: 
    potential_matches = re.findall(r'g\s*[a-z0-9]{1,3}\s*\.\s*[a-z0-9]{3,5}\s*\.\s*[a-z0-9]{2,4}.*?[a-f0-9]{32}', doc, re.IGNORECASE)

    matches = []
    gnps_domain = "gnps.ucsd.edu"
    for match in potential_matches:
        # Clean the match (remove spaces)
        cleaned = re.sub(r'\s+', '', match)
        # Check similarity
        similarity = fuzz.ratio(cleaned[:15], gnps_domain[:15])  # Compare first part
        if similarity > 50:  # Threshold
            matches.append(match)

    return matches

def hybrid(text):
    # Ultra-permissive pattern
    pattern = r'([gG][a-z0-9\s]{0,3}[nNuU][a-z0-9\s]{0,3}[pP][a-z0-9\s]{0,3}[sS5].*?[a-f0-9]{32})'
    
    candidates = re.findall(pattern, text, re.DOTALL | re.IGNORECASE)
    
    valid_links = []
    target = "gnps.ucsd.edu"
    
    for candidate in candidates:
        cleaned = re.sub(r'\s+', '', candidate)
        
        similarity = fuzz.ratio(cleaned[:15].lower(), target[:15])
        
        if similarity > 50:  # 50% similarity threshold
            valid_links.append(candidate)
    
    return valid_links


def regex1(doc:str) -> list[str]:
    pattern = re.compile(r'https?\s*:\s*\/\s*\/\s*gnps\s*\.\s*ucsd\s*\.\s*edu\s*\/\s*ProteoSAFe\s*\/\s*status\s*\.\s*js\s*p\s*\?\s*task\s*=\s*[a-f0-9]{32}', re.IGNORECASE)
    matches = pattern.findall(doc)
    return matches

def regex2(doc:str):
    pattern = re.compile(r'g\s*[nnu]\s*[pPbB]\s*[sS5]\s*\.\s*[uuv]\s*[cC]\s*[sS5]\s*[dD]\s*\.\s*[eE]\s*[dD]\s*[uuv]\s*[^\s]{0,100}?[a-f0-9]{32}', re.IGNORECASE)
    matches = pattern.findall(doc)
    return matches

def regex3(doc:str):
    pattern = re.compile(r'g\s*[a-z0-9]\s*[a-z0-9]\s*[a-z0-9]\s*\.\s*[a-z0-9]\s*[a-z0-9]\s*[a-z0-9]\s*[a-z0-9]\s*\.\s*[a-z0-9]\s*[a-z0-9]\s*[a-z0-9]\s*[^\s]{0,100}?[a-f0-9]{32}', re.IGNORECASE)
    matches = pattern.findall(doc)
    return matches

def info(path1:Path, path2:Path):
    df1 = pd.read_csv(path1)
    df1['PMID_cited'] = '32839597'
    df2 = pd.read_csv(path2)
    df2['PMID_cited'] = '27504778'
    df = pd.concat([df1,df2], join='inner')
    df.to_csv(merge,index=False)

    original_len = len(df)

    df = df.drop_duplicates(subset=['pmid'])

    unique_len = len(df)
    stat_duplicated = unique_len / original_len 

    df = df[df['downloaded']== 'yes']
    stat_download = len(df) / unique_len

    df.to_csv(merge_clean,index=False)

    print(f'Unique {stat_duplicated}, Downloaded {stat_download}')
    # Unique 0.8702962369895917, Downloaded 0.6562404170499847

def task_info():
    df = pd.read_csv(merge_clean)
    task_find_df = df[df['gnps_task_ids'].notna()]

    stat_task_find = len(task_find_df) / len(df)

    print(f'Paper with task find {len(task_find_df)} | {stat_task_find} % of original DataFrame')

    task_find_df.loc[:, 'gnps_task_ids'] = task_find_df['gnps_task_ids'].str.split(' | ')
    task_find_df.loc[:, 'gnps_methods'] = task_find_df['gnps_methods'].str.split(' | ')
    task_find_df = task_find_df.explode(['gnps_task_ids','gnps_methods'])
    print(f'Total tasks: {len(task_find_df)}')

    # Paper with task find 431 | 0.2014018691588785 % of original DataFrame
    # Total tasks: 1483

def generate_merged_plots(csv_file_path, folder_path=None):
    try:
        df = pd.read_csv(csv_file_path)
    except Exception as e:
        print(f"Error loading CSV: {e}")
        return

    # --- 1. DATA PROCESSING ---
    total_rows = len(df)
    
    # Logic for Jobs
    has_jobs_bool = df['gnps_2_jobs_downloaded'].astype(str).str.contains('yes', case=False, na=False)
    # Total job count (exploded)
    count_jobs_yes = df['gnps_2_jobs_downloaded'].astype(str).str.split('|').explode().str.contains('yes', case=False, na=False).sum()
    count_jobs_no = total_rows - has_jobs_bool.sum()

    print(f"Total jobs: {count_jobs_yes}, Total no jobs: {count_jobs_no}")

    # Logic for Datasets (MASSIVE)
    has_datasets_bool = df['MASSIVE'].notna() & (df['MASSIVE'].astype(str).str.strip() != '')
    count_datasets_yes = has_datasets_bool.sum()
    count_datasets_no = total_rows - count_datasets_yes

    print(f"Total datasets: {count_datasets_yes}, Total no datasets: {count_datasets_no}")

    # Logic for Pie Chart Categories
    count_only_jobs = (has_jobs_bool & ~has_datasets_bool).sum()
    count_only_datasets = (~has_jobs_bool & has_datasets_bool).sum()
    count_jobs_plus_datasets = (has_jobs_bool & has_datasets_bool).sum()
    prop_none = (total_rows - (count_only_jobs + count_only_datasets + count_jobs_plus_datasets)) / total_rows

    # --- 2. PLOTTING ---
    # width_ratios makes the bar chart area narrower so the bars look slim
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15, 7), gridspec_kw={'width_ratios': [2, 1]})

    # PIE CHART
    pie_labels = ['None', 'Only Jobs', 'Only Datasets', 'Jobs + Datasets']
    pie_sizes = [prop_none, count_only_jobs/total_rows, count_only_datasets/total_rows, count_jobs_plus_datasets/total_rows]
    ax1.pie(pie_sizes, labels=pie_labels, colors=['#5DADE2', '#F5B041', '#58D68D', '#EC7063'], autopct='%1.1f%%', startangle=140)
    ax1.set_title('(a) Article Proportions', fontsize=16, fontweight='bold', loc='left', pad=20)

    # STACKED BAR CHART
    bar_width = 0.35
    x_labels = ['GNPS Jobs', 'MASSIVE Datasets']
    
    # Bottom segments (Yes)
    ax2.bar(x_labels, [count_jobs_yes, count_datasets_yes], 
            color='#58D68D', label='Yes (Present)', width=bar_width)
    
    # Top segments (No)
    ax2.bar(x_labels, [count_jobs_no, count_datasets_no], 
            bottom=[count_jobs_yes, count_datasets_yes], 
            color='#5DADE2', label='No (Absent)', width=bar_width)

    ax2.set_title('(b) Total Absolute Counts', fontsize=16, fontweight='bold', loc='left', pad=20)
    ax2.set_ylabel('Count', fontsize=12)
    
    # Forcing the X-axis limits keeps the bars from stretching
    ax2.set_xlim(-0.7, 1.6) # Maintains the "slim" look
    ax2.legend(frameon=True)
    ax2.spines['top'].set_visible(False)
    ax2.spines['right'].set_visible(False)

    plt.tight_layout()
    
    if folder_path:
        plt.savefig(folder_path / 'merged_metrics.png', bbox_inches='tight')
    plt.show()

if __name__ == "__main__":

    folder = Path('data_retriever')
    path1 = folder / 'papers_summary_FBMN.csv'
    path2 = folder / 'papers_summary.csv'
    merge = folder/'merge.csv'
    merge_clean = folder/'merge_clean.csv'
    # Ensure your file is named correctly here
    generate_merged_plots(merge_clean,folder)


    #info(path1,path2)
    #task_info()