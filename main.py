import argparse
import os
import sys

from mapping.old.script2 import process_file


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="MetaBoKG",
        description="Convert metabolomics data files (mzTab, MAF, ISA-Tab) into a Knowledge Graph.",
    )

    # --- required positional / core arguments ---
    parser.add_argument(
        "file",
        help="Path to the input file to convert (.mzTab, .mztab, .tsv, .txt).",
    )
    parser.add_argument(
        "id",
        help="Unique identifier for this dataset (used in output filenames).",
    )

    # --- options ---
    parser.add_argument(
        "--no-materialize",
        dest="materialize",
        action="store_false",
        default=True,
        help="Skip KG materialisation (default: materialise).",
    )
    parser.add_argument(
        "--no-save",
        dest="save",
        action="store_false",
        default=True,
        help="Skip saving intermediate CSV files (default: save).",
    )
    parser.add_argument(
        "--rewrite",
        dest="rewrite",
        action="store_true",
        default=False,
        help="Force re-generation even if the KG file already exists (default: skip if cached).",
    )
    parser.add_argument(
        "--csv-dir",
        dest="csv_dir",
        default="mapping/csv_output",
        metavar="DIR",
        help="Directory where intermediate CSVs are saved (default: mapping/csv_output).",
    )
    parser.add_argument(
        "--kg-dir",
        dest="kg_dir",
        default="kg",
        metavar="DIR",
        help="Directory where the output KG (.ttl) is written (default: kg).",
    )

    return parser.parse_args()


def main() -> None:
    args = parse_args()

    file: str      = args.file
    data_id: str   = args.id
    materialize: bool = args.materialize
    save: bool        = args.save
    rewrite: bool     = args.rewrite
    csv_dir: str      = args.csv_dir
    kg_dir: str       = args.kg_dir

    if not os.path.exists(file):
        print(f"Error: input file not found: {file}", file=sys.stderr)
        sys.exit(1)

    process_file(file, data_id, materialize, save, rewrite)


if __name__ == "__main__":
    main()
