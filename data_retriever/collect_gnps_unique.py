import argparse
import re
from pathlib import Path

import pandas as pd
from tqdm import tqdm

GNPS_JOBS_DIR = Path("data_retriever/gnps_jobs")
OUTPUT_CSV = Path("data_retriever/gnps_unique_values.csv")

FILE_REGEX = re.compile(r".*/(METABOLOMICS-SNETS|FEATURE-BASED).*\.tsv$")

EXPECTED_COLUMNS = {
    'NumberHits',
    'superclass', 'class', 'subclass',
    'npclassifier_superclass', 'npclassifier_class', 'npclassifier_pathway',
    'MQScore', 'MZErrorPPM', 'SharedPeaks', 'MassDiff',
    'SpectrumID', 'Compound_Name', 'Pubmed_ID', 'IonMode',
    'Ion_Source', 'Instrument', 'Adduct', 'Precursor_MZ',
    'ExactMass', 'Charge', 'CAS_Number', 'Smiles', 'INCHI',
    'LibraryQualityString', 'Organism', 'InChIKey', '#Scan#'
}

TARGET_COLUMNS = ['Instrument', 'Adduct', 'LibraryQualityString']


def iter_files() -> list[Path]:
    return [
        p for p in GNPS_JOBS_DIR.glob("*/*/*.tsv")
        if FILE_REGEX.match(str(p)) and 'METABOLOMICS-SNETS-MZMINE' not in str(p)
    ]


def find_files_with_value(column: str, value: str) -> list[Path]:
    """Return files whose `column` contains `value` (exact match, as string)."""
    matches: list[Path] = []
    for f in tqdm(iter_files()):
        try:
            df = pd.read_csv(f, sep="\t", dtype=str, na_values=['', ' ', 'N/A'],
                             usecols=lambda c: c == column)
        except (ValueError, pd.errors.EmptyDataError) as e:
            tqdm.write(f"Skipping {f}: {e}")
            continue
        if column not in df.columns:
            continue
        if (df[column] == value).any():
            matches.append(f)
    return matches


def main() -> None:
    files = iter_files()
    print(f"Found {len(files)} matching files")

    unique_values: dict[str, set[str]] = {c: set() for c in TARGET_COLUMNS}
    extra_columns: set[str] = set()

    for f in tqdm(files):
        try:
            df = pd.read_csv(f, sep="\t", dtype=str, na_values=['', ' ', 'N/A'])
        except Exception as e:
            tqdm.write(f"Skipping {f}: {e}")
            continue

        for col in TARGET_COLUMNS:
            if col in df.columns:
                unique_values[col].update(df[col].dropna().unique())

        extra_columns.update(set(df.columns) - EXPECTED_COLUMNS)

        if 'LibraryQualityString' in df.columns and 'Library_Class' not in df.columns:
            print(f"LibraryQualityString column and not Library_Class in {f}")

        if 'LibMZ' in df.columns and 'Precursor_MZ' not in df.columns:
            print(f"LibMZ column and not Precursor_MZ in {f}")
    columns_data = {c: sorted(unique_values[c]) for c in TARGET_COLUMNS}
    columns_data['extra_columns'] = sorted(extra_columns)

    max_len = max(len(v) for v in columns_data.values())
    for k, v in columns_data.items():
        columns_data[k] = v + [None] * (max_len - len(v))

    out_df = pd.DataFrame(columns_data)
    out_df.to_csv(OUTPUT_CSV, index=False)
    print(f"Wrote {OUTPUT_CSV} with {max_len} rows")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("collect", help="Aggregate unique values into CSV (default)")
    search = sub.add_parser("search", help="List TSV files containing a column=value pair")
    search.add_argument("column")
    search.add_argument("value")
    args = parser.parse_args()

    if args.cmd == "search":
        results = find_files_with_value(args.column, args.value)
        print(f"\n{len(results)} files with {args.column}={args.value!r}:")
        for p in results:
            print(p)
    else:
        main()
