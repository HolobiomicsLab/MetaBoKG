#!/usr/bin/env python3
"""
Script to create a multi-level accuracy table for research paper.
Compares curated matched_terms.csv with non-curated *_matched.csv files.
"""

import pandas as pd
import numpy as np
from pathlib import Path
from typing import Dict, Tuple


class MatchingMetrics:
    """Calculate accuracy metrics for matched terms."""
    
    def __init__(self):
        self.columns = [
            'SampleExtractionMethod',
            'SampleCollectionMethod',
            'IonizationSourceAndPolarity',
            'InternalStandardsUsed'
        ]
    
    def read_curated_file(self, column_name: str) -> pd.DataFrame:
        """Read curated matched_terms.csv file."""
        curated_path = Path('utils/reDU_mapping') / column_name / 'matched_terms.csv'
        try:
            df = pd.read_csv(curated_path)
            return df
        except FileNotFoundError:
            print(f"Warning: Curated file not found at {curated_path}")
            return pd.DataFrame(columns=['term', 'uri'])
    
    def read_non_curated_file(self, column_name: str) -> pd.DataFrame:
        """Read non-curated *_matched.csv file."""
        non_curated_path = Path('utils/OLS') / f"{column_name}_matched.csv"
        try:
            df = pd.read_csv(non_curated_path)
            return df
        except FileNotFoundError:
            print(f"Warning: Non-curated file not found at {non_curated_path}")
            return pd.DataFrame()
    
    def parse_uris(self, uris_str: str) -> set:
        """Parse URI string into a set of individual URIs."""
        """if pd.isna(uri_string) or uri_string == 'null':
            return set()"""
        # Handle multiple URIs separated by semicolons or dashes
        """uris = str(uri_string).replace('-null', '').replace('null-', '').replace('null', '')"""
        """if pd.isna(uris_str):
            return set('nan')
        uris = uris_str.split(';') if ';' in uris_str else [uris_str]"""
        uris = set()
        uri_value = str(uris_str)
        if ';' in uri_value:
            for uri in uri_value.split(';'):
                uris.add(uri)
        else:
            uris.add(uri_value)
        return uris
    
    def get_top_k_uris(self, row: pd.Series, k: int) -> set:
        """Extract top-k URIs from non-curated row."""
        uris = set()
        for i in range(1, k + 1):
            uri_col = f'uri_{i}'
            if uri_col in row.index:
                uri_value = str(row[uri_col])
                if ';' in uri_value:
                    for uri in uri_value.split(';'):
                        uris.add(uri)
                else:
                    uris.add(uri_value)
        return uris
    
    def calculate_metrics(self, curated_df: pd.DataFrame, non_curated_df: pd.DataFrame, k: int) -> Tuple[float, int, int]:
        """
        Calculate accuracy for top-k matches.
        
        Accuracy: (True Positives) / (Total Predictions)
        
        Returns:
            accuracy, correct_matches, total_terms
        """
        if curated_df.empty or non_curated_df.empty:
            return 0.0, 0, 0
        
        curated_df.drop(columns=['uri_1', 'uri_2', 'uri_3', 'uri_4', 'uri_5'], errors='ignore', inplace=True)
        
        # Merge on term to align rows
        merged = curated_df.merge(non_curated_df, on='term', how='inner')
        
        if merged.empty:
            return 0.0, 0, 0
        
        total_terms = len(merged)
        correct_matches = 0
        
        for _, row in merged.iterrows():
            # Parse curated URIs (ground truth)
            curated_uris = self.parse_uris(row['uri'])
            
            # Get top-k predicted URIs
            predicted_uris = self.get_top_k_uris(row, k)

            print(f"{curated_uris=} {predicted_uris=}")
            
            # Check if any curated URI is in the top-k predictions
            if curated_uris and predicted_uris:
                if curated_uris & predicted_uris:  # Intersection
                    correct_matches += 1
        
        # Accuracy: correct matches / total evaluated terms
        accuracy = (correct_matches / total_terms * 100) if total_terms > 0 else 0.0
        
        return accuracy, correct_matches, total_terms
    
    def calculate_micro_metrics(self, curated_df: pd.DataFrame, non_curated_df: pd.DataFrame, k: int) -> Tuple[float, int, int]:
        """
        Calculate micro-averaged accuracy for top-k matches.
        Explodes compound terms (separated by ';') and counts each unique term only once.
        
        Returns:
            accuracy, correct_matches, total_unique_terms
        """
        if curated_df.empty or non_curated_df.empty:
            return 0.0, 0, 0
        
        curated_df_copy = curated_df.copy()
        curated_df_copy.drop(columns=['uri_1', 'uri_2', 'uri_3', 'uri_4', 'uri_5'], errors='ignore', inplace=True)

        merged = curated_df_copy.merge(non_curated_df, on='term', how='inner')
        #merged = merged.replace(pd.NA, 'null')
        #merged = merged.replace('Nan', 'null')
        merged = merged.fillna('null')

        

        merged['term'] = merged['term'].str.replace(',boiling','')
        merged['term'] = merged['term'].str.replace(', NOS','')
        merged['term'] = merged['term'].str.replace(' NOS','')

        merged = merged[['term','uri'] + [f'uri_{i}' for i in range(1, k + 1) if f'uri_{i}' in merged.columns]]

        print(merged.head(20))

        separators = [';',',', '-']
        for sep in separators:
            if merged['term'].str.contains(sep).any():
                merged['term'] = merged['term'].str.split(sep)
                break

        # 2. Explode the term parts
        #df_exploded_term = merged.explode('term_parts')

        uri_cols = [col for col in merged.columns if col.startswith('uri')]
        for col in uri_cols:
            if col.startswith('uri'):
                merged[col] = merged[col].str.split(';')

        print(merged.head(35))

        # Debug: Check list lengths for each row before explode
        print("\n" + "="*80)
        print("CHECKING LIST LENGTHS BEFORE EXPLODE")
        print("="*80)
        
        mismatched_rows = []
        for idx, row in merged.iterrows():
            lengths = {}
            for col in merged.columns:
                if isinstance(row[col], list):
                    lengths[col] = len(row[col])
                else:
                    # Convert non-list values to list for consistency
                    lengths[col] = 1
            
            # Check if all lengths are the same
            unique_lengths = set(lengths.values())
            if len(unique_lengths) > 1:
                mismatched_rows.append({
                    'index': idx,
                    'lengths': lengths,
                    'term': row['term'] if not isinstance(row['term'], list) else row['term'][0] if row['term'] else 'N/A'
                })
                print(f"\n⚠️  Row {idx} has MISMATCHED element counts:")
                print(f"   Term: {row['term']}")
                for col, length in lengths.items():
                    print(f"   {col}: {length} elements")
        
        if mismatched_rows:
            print(f"\n{'='*80}")
            print(f"SUMMARY: Found {len(mismatched_rows)} rows with mismatched element counts")
            print(f"{'='*80}")
            for mismatch in mismatched_rows:
                print(f"Index {mismatch['index']}: {mismatch['lengths']}")
        else:
            print("\n✓ All rows have matching element counts")
        print("="*80 + "\n")

        merged = merged.explode(list(merged.columns))



        merged = merged.drop_duplicates(subset=['term'], keep='first')
        
        # Explode compound terms into individual terms
        # Split 'term' column by ';' and create separate rows for each term
        """exploded_rows = []
        for _, row in curated_df_copy.iterrows():
            term_str = str(row['term'])
            if ';' in term_str:
                # Split compound term
                individual_terms = [t.strip() for t in term_str.split(';')]
                for individual_term in individual_terms:
                    new_row = row.copy()
                    new_row['term'] = individual_term
                    exploded_rows.append(new_row)
            else:
                exploded_rows.append(row)
        
        if not exploded_rows:
            return 0.0, 0, 0
            
        curated_df_exploded = pd.DataFrame(exploded_rows)
        
        # Deduplicate by term - keep first occurrence only
        curated_df_unique = curated_df_exploded.drop_duplicates(subset=['term'], keep='first')"""
        
        # Merge on term to align rows
        
        
        if merged.empty:
            return 0.0, 0, 0
        
        total_unique_terms = len(merged)
        correct_matches = 0
        
        for _, row in merged.iterrows():
            # Parse curated URIs (ground truth)
            curated_uris = self.parse_uris(row['uri'])
            
            # Get top-k predicted URIs
            predicted_uris = self.get_top_k_uris(row, k)
            
            # Check if any curated URI is in the top-k predictions
            if curated_uris and predicted_uris:
                if curated_uris & predicted_uris:  # Intersection
                    correct_matches += 1
        
        # Accuracy: correct matches / total unique terms
        accuracy = (correct_matches / total_unique_terms * 100) if total_unique_terms > 0 else 0.0
        
        return accuracy, correct_matches, total_unique_terms
    
    def generate_metrics_table(self) -> pd.DataFrame:
        """Generate the complete metrics table for all columns with macro and micro averaging."""
        metrics_data = {'Macro': {'Accuracy': {'Top-1': {}, 'Top-5': {}}}, 'Micro': {'Accuracy': {'Top-1': {}, 'Top-5': {}}}}
        
        for column_name in self.columns:

            # Read files
            curated_df = self.read_curated_file(column_name)
            non_curated_df = self.read_non_curated_file(column_name)

            print(f"\nProcessing {column_name} with top-1 (Macro)...")
            
            # Calculate macro metrics for top-1 (per row)
            acc_top1, correct_1, total_1 = self.calculate_metrics(curated_df, non_curated_df, k=1)
            
            print(f"\nProcessing {column_name} with top-5 (Macro)...")
            # Calculate macro metrics for top-5 (per row)
            acc_top5, correct_5, total_5 = self.calculate_metrics(curated_df, non_curated_df, k=5)
            
            # Store macro metrics (per column)
            metrics_data['Macro']['Accuracy']['Top-1'][column_name] = f"{acc_top1:.2f}"
            metrics_data['Macro']['Accuracy']['Top-5'][column_name] = f"{acc_top5:.2f}"
            
            print(f"\nProcessing {column_name} with top-1 (Micro - exploded unique terms)...")
            # Calculate micro metrics for top-1 (explode compound terms, count unique only)
            micro_acc_1, micro_correct_1, micro_total_1 = self.calculate_micro_metrics(curated_df, non_curated_df, k=1)
            
            print(f"\nProcessing {column_name} with top-5 (Micro - exploded unique terms)...")
            # Calculate micro metrics for top-5 (explode compound terms, count unique only)
            micro_acc_5, micro_correct_5, micro_total_5 = self.calculate_micro_metrics(curated_df, non_curated_df, k=5)

            metrics_data['Micro']['Accuracy']['Top-1'][column_name] = f"{micro_acc_1:.2f}"
            metrics_data['Micro']['Accuracy']['Top-5'][column_name] = f"{micro_acc_5:.2f}"
        
        # Create multi-index dataframe with macro metrics
        rows = []
        for scale in ['Macro', 'Micro']:
            for top_k in ['Top-1', 'Top-5']:
                row = {'K': top_k, 'Averaging': scale}
                for col in self.columns:
                    row[col] = metrics_data[scale]['Accuracy'][top_k][col]
                rows.append(row)
        
        df = pd.DataFrame(rows)
        return df
    
    def create_latex_table(self, df: pd.DataFrame) -> str:
        """Create a LaTeX table from the metrics dataframe."""
        latex = "\\begin{table}[h]\n"
        latex += "\\centering\n"
        latex += "\\caption{Accuracy Metrics for Ontology Term Matching}\n"
        latex += "\\label{tab:matching_metrics}\n"
        
        # Build header with column names (added Averaging column)
        header = "\\begin{tabular}{ll"
        for _ in self.columns:
            header += "c"
        header += "}\n"
        latex += header
        
        latex += "\\hline\n"
        latex += "\\textbf{K} & \\textbf{Avg}"
        for col in self.columns:
            latex += f" & \\textbf{{{col}}}"
        latex += " \\\\\n"
        latex += "\\hline\n"
        
        # Add rows
        for _, row in df.iterrows():
            k = row['K']
            avg = row['Averaging']
            latex += f"{k} & {avg}"
            for col in self.columns:
                latex += f" & {row[col]}\\%"
            latex += " \\\\\n"
        
        latex += "\\hline\n"
        latex += "\\end{tabular}\n"
        latex += "\\end{table}"
        
        return latex
    
    def create_markdown_table(self, df: pd.DataFrame) -> str:
        """Create a Markdown table from the metrics dataframe."""
        md = "# Ontology Term Matching Metrics\n\n"
        md += "## Macro-averaging: metrics calculated per column\n"
        md += "## Micro-averaging: metrics calculated across all terms from all columns\n\n"
        
        # Build header
        md += "| K | Averaging |"
        for col in self.columns:
            md += f" {col} |"
        md += "\n"
        
        # Build separator
        md += "|---|-----------|"
        for _ in self.columns:
            md += "------|"
        md += "\n"
        
        # Add rows
        for _, row in df.iterrows():
            k = row['K']
            avg = row['Averaging']
            md += f"| {k} | {avg} |"
            for col in self.columns:
                md += f" {row[col]}% |"
            md += "\n"
        
        return md


def main():
    """Main function to generate the research table."""
    
    # Create metrics calculator
    metrics = MatchingMetrics()
    
    # Generate metrics table
    print("Generating metrics table...")
    df = metrics.generate_metrics_table()
    
    # Display the dataframe
    print("\n" + "="*80)
    print("METRICS TABLE")
    print("="*80)
    print(df.to_string(index=False))
    print("="*80)
    
    # Save to CSV
    output_csv = 'matching_metrics.csv'
    df.to_csv(output_csv, index=False)
    print(f"\n✓ CSV saved to: {output_csv}")
    
    # Create and save Markdown table
    md_table = metrics.create_markdown_table(df)
    output_md = 'matching_metrics.md'
    with open(output_md, 'w') as f:
        f.write(md_table)
    print(f"✓ Markdown table saved to: {output_md}")
    
    print("\n" + "="*80)
    print("MARKDOWN TABLE")
    print("="*80)
    print(md_table)
    print("="*80)


if __name__ == '__main__':
    main()

