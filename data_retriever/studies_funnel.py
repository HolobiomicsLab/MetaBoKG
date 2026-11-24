"""Funnel of the MetaboLights and Metabolomics Workbench studies, one per repository.

1. studies Pan-ReDU lists (test/data/redu_metadata.tsv), which
   download_studies.py downloads;
2. studies whose file tree was downloaded (a non-empty file_tree.json);
3. studies mapped by mapping/script.py (a graph in mapping/kg): MetaboLights
   MAFs with abundances linked to a data file, Workbench analyses with a
   metabolite table. The subtitle counts those with at least one file USI
   that Pan-ReDU lists (the file node merges with Pan-ReDU's).

    python -m data_retriever.studies_funnel
"""
import argparse
import json
import re
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

REPOS = {
    "MTBLS": {
        "name": "MetaboLights",
        "prefix": "MTBLS",
        "dir": Path("data_retriever/mtbls_study"),
        "files_csv": "mtbls_files.csv",
        "mapped": "Studies mapped (MAF abundances linked to data files)",
        "colors": ["#2d6a4f", "#40916c", "#52b788"],
        "text": "white",
    },
    "MW": {
        "name": "Metabolomics Workbench",
        "prefix": "ST",
        "dir": Path("data_retriever/mw_study"),
        "files_csv": "mw_files.csv",
        "mapped": "Studies mapped (with a metabolite table)",
        "colors": ["#e0a800", "#f2c12e", "#f7d65c"],
        "text": "#3b2f00",
    },
}


def _has_tree(path: Path) -> bool:
    try:
        return bool(json.loads(path.read_text())["files"])
    except (OSError, ValueError, KeyError):
        return False


def counts(redu_tsv: Path, kg_dir: Path, csv_dir: Path) -> dict[str, list]:
    redu = pd.read_csv(redu_tsv, sep="\t", usecols=["ATTRIBUTE_DatasetAccession"], dtype=str)
    accessions = set(redu["ATTRIBUTE_DatasetAccession"].dropna())
    graphs = {re.split(r"[_.]", p.name, maxsplit=1)[0] for p in kg_dir.iterdir()}
    out = {}
    for key, repo in REPOS.items():
        listed = {a for a in accessions if a.startswith(repo["prefix"])}
        with_tree = {s for s in listed if _has_tree(repo["dir"] / s / "file_tree.json")}
        mapped = {s for s in graphs if s.startswith(repo["prefix"]) and re.fullmatch(rf"{repo['prefix']}\d+", s)}
        merged = set()
        for f in (csv_dir / key).glob(f"*/{repo['files_csv']}"):
            df = pd.read_csv(f, usecols=["study_id", "in_pan_redu"], dtype=str)
            merged |= set(df.loc[df["in_pan_redu"].str.lower().eq("true"), "study_id"])
        out[key] = [
            ("Studies listed in Pan-ReDU", len(listed), None),
            ("Studies downloaded (with a file tree)", len(with_tree), None),
            (repo["mapped"], len(mapped), f"{len(merged & mapped):,} with ≥1 file USI in Pan-ReDU"),
        ]
    return out


def _funnel(ax, title: str, stages: list, colors: list, text: str) -> None:
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")
    ax.text(50, 98, title, ha="center", va="center", fontsize=20, fontweight="bold", color="#333")
    height, gap, top = 22, 9, 90
    for i, (label, value, sub) in enumerate(stages):
        inset = 4 + 6 * i
        y = top - (i + 1) * height - i * gap
        ax.add_patch(FancyBboxPatch(
            (inset, y), 100 - 2 * inset, height, boxstyle="round,pad=0,rounding_size=2.5",
            facecolor=colors[i], edgecolor="none", mutation_aspect=1,
        ))
        ax.text(50, y + height * 0.78, label, ha="center", va="center",
                fontsize=14, fontweight="bold", color=text)
        ax.text(50, y + height * (0.42 if sub else 0.38), f"{value:,}", ha="center", va="center",
                fontsize=36, fontweight="bold", color=text)
        if sub:
            ax.text(50, y + height * 0.12, sub, ha="center", va="center", fontsize=13, color=text)
        if i < len(stages) - 1:
            ax.add_patch(FancyArrowPatch((50, y - 0.5), (50, y - gap + 0.5), arrowstyle="-|>",
                                         mutation_scale=14, linewidth=2.5, color="#444"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--redu", type=Path, default=Path("test/data/redu_metadata.tsv"))
    parser.add_argument("--kg", type=Path, default=Path("mapping/kg"))
    parser.add_argument("--csv", type=Path, default=Path("mapping/csv_output"))
    parser.add_argument("--out", type=Path, default=Path("data_retriever/studies_funnel.png"))
    args = parser.parse_args()

    data = counts(args.redu, args.kg, args.csv)
    fig, axes = plt.subplots(1, 2, figsize=(20, 11))
    for ax, (key, stages) in zip(axes, data.items()):
        _funnel(ax, REPOS[key]["name"], stages, REPOS[key]["colors"], REPOS[key]["text"])
        print(REPOS[key]["name"], [(s[0], s[1], s[2]) for s in stages])
    fig.tight_layout()
    fig.savefig(args.out, dpi=100, bbox_inches="tight", facecolor="white")
    print(f"-> {args.out}")


if __name__ == "__main__":
    main()
