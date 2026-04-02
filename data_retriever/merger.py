from pathlib import Path
import re

import pandas as pd
from fuzzywuzzy import fuzz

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



folder = Path('data_retriever')
path1 = folder / 'papers_summary_FBMN.csv'
path2 = folder / 'papers_summary.csv'
merge = folder/'merge.csv'
merge_clean = folder/'merge_clean.csv'
#info(path1,path2)
task_info()