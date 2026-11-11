from pathlib import Path

import pandas as pd

import matplotlib.pyplot as plt

def downloaded_papers(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    return df[df['downloaded'] == 'yes']


def task_info():
    df = downloaded_papers(papers)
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
        df = downloaded_papers(csv_file_path)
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
    papers = folder / 'papers_summary.csv'
    generate_merged_plots(papers, folder)
