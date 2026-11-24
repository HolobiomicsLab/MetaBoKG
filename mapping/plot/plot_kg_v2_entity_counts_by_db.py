"""MetaboKG KG version 2: core entity counts per source database.

Counts from the Virtuoso endpoint (2026-11-18):
- molecular annotation: members of the GNPS catalog jobs (incl. the MZMINE
  jobs and GNPS2 job bf9e7840 added on 2026-11-18), annotations derived from
  MetaboLights MAF / Metabolomics Workbench mwTab features;
- sample: Pan-ReDU samples, database taken from the raw file USI;
- task: dcat:dataset of the GNPS catalog (GNPS jobs) for MassIVE / GNPS, of
  the MetaboLights / Metabolomics Workbench catalogs (studies) otherwise
  (2026-11-19);
- paper: dct:BibliographicResource referencing a dataset of each dcat:Catalog
  (MassIVE and GNPS catalogs together for MassIVE / GNPS);
- cellular organism: distinct source organisms of the samples of each database
  (an organism shared by two databases is counted in both).
"""

import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np

ENTITIES = ["molecular annotation", "sample", "task", "paper", "cellular organism"]
# database -> counts in ENTITIES order
DATA = {
    "MassIVE / GNPS": [452_830, 44_224, 822, 197, 3_372],
    "MetaboLights": [4_897_468, 240_191, 1_610, 735, 1_755],
    "Metabolomics Workbench": [1_023_646, 180_965, 2_245, 44, 1_540],
}

SURFACE = "#fcfcfb"
TEXT_PRIMARY = "#0b0b0b"
TEXT_SECONDARY = "#52514e"
TEXT_MUTED = "#898781"
GRIDLINE = "#e1e0d9"
COLORS = ["#2a78d6", "#eb6834", "#1baf7a"]  # categorical slots 1-3


def short(v: float) -> str:
    if v >= 1_000_000:
        return f"{v / 1_000_000:.1f}M"
    if v >= 1_000:
        return f"{v / 1_000:.0f}K" if v >= 10_000 else f"{v / 1_000:.1f}K"
    return f"{v:.0f}"


x = np.arange(len(ENTITIES))
n = len(DATA)
width = 0.26

fig, ax = plt.subplots(figsize=(11.5, 6.2), facecolor=SURFACE)
ax.set_facecolor(SURFACE)

for i, ((db, values), color) in enumerate(zip(DATA.items(), COLORS)):
    offset = (i - (n - 1) / 2) * (width + 0.02)
    bars = ax.bar(x + offset, values, width=width, color=color, label=db, zorder=3)
    for bar, v in zip(bars, values):
        ax.annotate(
            short(v),
            (bar.get_x() + bar.get_width() / 2, v),
            xytext=(0, 3),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=8,
            color=TEXT_SECONDARY,
        )

ax.set_yscale("log")
ax.set_ylim(10, 20_000_000)
ax.yaxis.set_major_locator(mticker.LogLocator(base=10.0))
ax.yaxis.set_major_formatter(
    mticker.FuncFormatter(
        lambda v, _: f"{v / 1_000_000:g}M" if v >= 1_000_000
        else (f"{v / 1_000:g}K" if v >= 1_000 else f"{v:g}")
    )
)
ax.yaxis.set_minor_formatter(mticker.NullFormatter())

ax.set_xticks(x, ENTITIES)
ax.grid(axis="y", which="major", color=GRIDLINE, linewidth=1, zorder=0)
ax.set_axisbelow(True)
for spine in ax.spines.values():
    spine.set_visible(False)
ax.tick_params(axis="y", which="major", colors=TEXT_MUTED, labelsize=10)
ax.tick_params(axis="y", which="minor", length=0)
ax.tick_params(axis="x", colors=TEXT_PRIMARY, labelsize=10.5, length=0)

ax.legend(frameon=False, loc="upper right", fontsize=10, labelcolor=TEXT_PRIMARY)
ax.set_title(
    "MetaboKG entity counts per database — KG version 2",
    loc="left",
    fontsize=13,
    fontweight="bold",
    color=TEXT_PRIMARY,
    pad=14,
)

fig.tight_layout(rect=(0, 0.02, 1, 0.95))
output_path = "kg_v2_entity_counts_by_db.png"
fig.savefig(output_path, dpi=200, facecolor=SURFACE)
print(f"Saved plot to {output_path}")
