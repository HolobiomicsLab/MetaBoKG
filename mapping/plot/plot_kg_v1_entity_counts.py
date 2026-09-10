"""Plot the number of distinct entities per node type for MetaboKG KG version 1."""

import matplotlib.pyplot as plt
import matplotlib.ticker as mticker

DATA = [
    ("MSn spectrum", 8_633_497),
    ("consensus spectrum", 997_211),
    ("feature", 872_305),
    ("molecular annotation", 224_860),
    ("spectrum identification result details", 224_860),
    ("sample", 196_446),
    ("sampling", 196_446),
    ("experimental protocol", 196_446),
    ("spectrum cluster", 150_900),
    ("library spectrum", 61_956),
    ("cellular organism", 15_175),
]

SURFACE = "#fcfcfb"
TEXT_PRIMARY = "#0b0b0b"
TEXT_SECONDARY = "#52514e"
TEXT_MUTED = "#898781"
GRIDLINE = "#e1e0d9"
BAR_COLOR = "#2a78d6"

names = [d[0] for d in DATA]
values = [d[1] for d in DATA]

fig, ax = plt.subplots(figsize=(11, 6.5), facecolor=SURFACE)
ax.set_facecolor(SURFACE)

bars = ax.bar(names, values, color=BAR_COLOR, width=0.55, zorder=3)

ax.set_yscale("log")
ax.set_ylim(10_000, 20_000_000)

ax.yaxis.set_major_locator(mticker.LogLocator(base=10.0))
ax.yaxis.set_major_formatter(
    mticker.FuncFormatter(
        lambda v, _: f"{v / 1_000_000:g}M" if v >= 1_000_000 else f"{v / 1_000:g}K"
    )
)

ax.grid(axis="y", which="major", color=GRIDLINE, linewidth=1, zorder=0)
ax.set_axisbelow(True)

for spine in ax.spines.values():
    spine.set_visible(False)

ax.tick_params(axis="y", which="major", colors=TEXT_MUTED, labelsize=10)
ax.tick_params(axis="y", which="minor", length=0)
ax.yaxis.set_minor_formatter(mticker.NullFormatter())
ax.tick_params(axis="x", colors=TEXT_PRIMARY, labelsize=9.5, length=0)
plt.setp(ax.get_xticklabels(), rotation=35, ha="right", rotation_mode="anchor")

ax.set_title(
    "MetaboKG entity counts — KG version 1",
    loc="left",
    fontsize=13,
    fontweight="bold",
    color=TEXT_PRIMARY,
    pad=14,
)

fig.tight_layout(rect=(0, 0.03, 1, 0.90))

output_path = "kg_v1_entity_counts.png"
fig.savefig(output_path, dpi=200, facecolor=SURFACE)
print(f"Saved plot to {output_path}")
