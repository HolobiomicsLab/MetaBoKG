"""Compare MetaboKG entity counts of KG version 1 and version 2, MassIVE/GNPS part only.

Version 2 counts come from the Virtuoso endpoint (2026-11-18), restricted to
the MassIVE side: GNPS task outputs (MN/FBMN) and the Pan-ReDU samples of
MassIVE raw files. MSn spectra are only those of GNPS tasks (MS:1000580),
not the MassIVE scans matched by spectrum_match. Features are those not
derived from a MetaboLights / Metabolomics Workbench annotation file (FBMN
and METABOLOMICS-SNETS-MZMINE jobs); molecular annotations are the members
of the jobs of the GNPS catalog. Counts include the MZMINE jobs and GNPS2
job bf9e7840 added on 2026-11-18.
"""

import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np

# (entity, KG v1, KG v2)
DATA = [
    ("MSn spectrum", 8_633_497, 234_553),
    ("consensus spectrum", 997_211, 3_088_349),
    ("feature", 872_305, 2_942_877),
    ("molecular annotation", 224_860, 452_830),
    ("sample", 196_446, 44_224),
    ("spectrum cluster", 150_900, 234_553),
    ("library spectrum", 61_956, 143_950),
    ("cellular organism", 15_175, 3_372),
]

SURFACE = "#fcfcfb"
TEXT_PRIMARY = "#0b0b0b"
TEXT_SECONDARY = "#52514e"
TEXT_MUTED = "#898781"
GRIDLINE = "#e1e0d9"
SERIES = {"KG version 1": "#2a78d6", "KG version 2": "#eb6834"}


def short(v: float) -> str:
    if v >= 1_000_000:
        return f"{v / 1_000_000:.1f}M"
    if v >= 1_000:
        return f"{v / 1_000:.0f}K"
    return f"{v:.0f}"


names = [d[0] for d in DATA]
x = np.arange(len(DATA))
width = 0.36

fig, ax = plt.subplots(figsize=(12, 6.8), facecolor=SURFACE)
ax.set_facecolor(SURFACE)

for i, (label, color) in enumerate(SERIES.items()):
    values = [d[1 + i] for d in DATA]
    offset = (i - 0.5) * (width + 0.02)  # 2-unit surface gap between paired bars
    bars = ax.bar(x + offset, values, width=width, color=color, label=label, zorder=3)
    for bar, v in zip(bars, values):
        ax.annotate(
            short(v),
            (bar.get_x() + bar.get_width() / 2, v),
            xytext=(0, 3),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=7,
            color=TEXT_SECONDARY,
        )

ax.set_yscale("log")
ax.set_ylim(1_000, 30_000_000)
ax.yaxis.set_major_locator(mticker.LogLocator(base=10.0))
ax.yaxis.set_major_formatter(
    mticker.FuncFormatter(
        lambda v, _: f"{v / 1_000_000:g}M" if v >= 1_000_000 else f"{v / 1_000:g}K"
    )
)
ax.yaxis.set_minor_formatter(mticker.NullFormatter())

ax.set_xticks(x, names)
ax.grid(axis="y", which="major", color=GRIDLINE, linewidth=1, zorder=0)
ax.set_axisbelow(True)
for spine in ax.spines.values():
    spine.set_visible(False)
ax.tick_params(axis="y", which="major", colors=TEXT_MUTED, labelsize=10)
ax.tick_params(axis="y", which="minor", length=0)
ax.tick_params(axis="x", colors=TEXT_PRIMARY, labelsize=9.5, length=0)
plt.setp(ax.get_xticklabels(), rotation=35, ha="right", rotation_mode="anchor")

ax.legend(frameon=False, loc="upper right", fontsize=10, labelcolor=TEXT_PRIMARY)
ax.set_title(
    "MetaboKG entity counts, MassIVE/GNPS — KG version 1 vs version 2",
    loc="left",
    fontsize=13,
    fontweight="bold",
    color=TEXT_PRIMARY,
    pad=14,
)

fig.tight_layout(rect=(0, 0.03, 1, 0.95))
output_path = "kg_v2_massive_entity_counts.png"
fig.savefig(output_path, dpi=200, facecolor=SURFACE)
print(f"Saved plot to {output_path}")
