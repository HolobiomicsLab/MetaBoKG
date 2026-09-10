"""Plot how far the GNPS files and collections reach into the Pan-ReDU metadata.

Reads what base_matching.py wrote under metadata_recon/matching/ (run it first)
and draws two figures:
  matching_files.png       every distinct mzML file the sources tables list,
                           split between exact basename matches, the matches the
                           rules distilled from the LLM agent reports add, and
                           the files no metadata describes;
  matching_collections.png the MassIVE collections cited by the corpus, narrowed
                           down to those a GNPS job is linked to, those Pan-ReDU
                           describes, and those that end up with a mapped file.
"""

import os
from glob import glob

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt
import pandas as pd

from base_matching import (
    GNPS_DIR,
    OUT_DIR,
    REDU_FILE,
    ROOT,
    normalize,
)

JOB_LINKS_FILE = os.path.join(ROOT, 'metadata_recon', 'job_massive_llm_corrected.csv')
MERGE_CLEAN_FILE = os.path.join('data_retriever', 'merge_clean.csv')
FILES_PLOT = os.path.join(OUT_DIR, 'matching_files.png')
COLLECTIONS_PLOT = os.path.join(OUT_DIR, 'matching_collections.png')

EXACT = '#2a78d6'
MAPPED = '#2a78d6'
DESCRIBED = '#1baf7a'
LINKED = '#eda100'
OTHER = '#eb6834'
MISSING = '#d8d7d2'
INK = '#0b0b0b'
MUTED = '#52514e'


def read_links():
    """Task ids and MassIVE ids the LLM extraction attached to a GNPS job."""
    links = pd.read_csv(JOB_LINKS_FILE)
    links = links[links['massive_ids'].notna()]
    links = links[links['massive_ids'].astype(str).str.strip().ne('')]
    ids = links['massive_ids'].astype(str).str.split('|').explode().str.strip()
    return set(links['task_id']), set(ids[ids.ne('')])


def cited_collections() -> set[str]:
    """Every MassIVE id the corpus of papers points at."""
    merged = pd.read_csv(MERGE_CLEAN_FILE, usecols=['MASSIVE'])
    ids = merged['MASSIVE'].dropna().astype(str).str.split(r'[|,;\s]+').explode()
    ids = ids.str.strip()
    return set(ids[ids.ne('')])


def collect():
    """Tally, per match method, the files each job got out of Pan-ReDU."""
    stats = {'total': 0, 'exact': 0, 'other': 0}
    mapped_collections: set[str] = set()

    for source_path in sorted(glob(os.path.join(GNPS_DIR, '*', 'sources.csv'))):
        folder = os.path.basename(os.path.dirname(source_path))

        source = pd.read_csv(source_path, usecols=['mzml'])
        bases = normalize(source['mzml'])
        stats['total'] += bases[bases != ''].nunique()

        match_path = os.path.join(OUT_DIR, f'{folder}.csv')
        if not os.path.exists(match_path):
            continue

        merged = pd.read_csv(match_path, usecols=['base', 'collectionID', 'filename',
                                                  'match_method'])
        hits = merged[merged['filename'].notna()]
        if hits.empty:
            continue

        mapped_collections.update(hits['collectionID'].unique())

        # anything that needed normalization (or a dropped token) is "other"
        exact = set(hits[hits['match_method'] == 'exact']['base'])
        other = set(hits['base']) - exact
        stats['exact'] += len(exact)
        stats['other'] += len(other)

    return stats, mapped_collections


def stacked(ax, y, segments, total, label):
    """One horizontal bar, its segments labelled in place and kept 2px apart."""
    left = 0
    for value, color in segments:
        if value:
            # a sliver thinner than the separator would be swallowed by it
            edge = 2 if value / total > 0.01 else 0
            ax.barh(y, value, left=left, height=0.5, color=color, linewidth=edge,
                    edgecolor='#fcfcfb', zorder=3)
            if value / total > 0.06:
                ax.text(left + value / 2, y, f'{value:,}', ha='center', va='center',
                        color=MUTED if color == MISSING else 'white',
                        fontsize=9, fontweight='bold', zorder=4)
        left += value
    ax.text(0, y - 0.36, label, ha='left', va='bottom', color=INK, fontsize=10)


def style(ax, total, title, subtitle, nrows):
    ax.set_xlim(0, total * 1.02)
    ax.set_ylim(nrows - 0.35, -0.85)
    ax.set_yticks([])
    ax.xaxis.set_major_formatter(lambda v, _: f'{v:,.0f}')
    ax.tick_params(axis='x', colors=MUTED, labelsize=8, length=0)
    ax.grid(axis='x', color='#ebeae5', linewidth=1, zorder=0)
    ax.set_axisbelow(True)
    for side in ('top', 'right', 'left'):
        ax.spines[side].set_visible(False)
    ax.spines['bottom'].set_color('#ebeae5')
    ax.set_title(title, loc='left', color=INK, fontsize=13, fontweight='bold', pad=28)
    ax.text(0, 1.05, subtitle, transform=ax.transAxes, color=MUTED, fontsize=9,
            va='bottom')


def save(fig, path):
    fig.savefig(path, dpi=200, bbox_inches='tight', facecolor=fig.get_facecolor())
    print('written to', path)


def plot_files(stats, mapped):
    """One bar over every file the sources tables list."""
    total = stats['total']
    exact, other = stats['exact'], stats['other']
    matched = exact + other

    fig, ax = plt.subplots(figsize=(10, 3.2))
    fig.patch.set_facecolor('#fcfcfb')
    ax.set_facecolor('#fcfcfb')

    stacked(ax, 0, [
        (exact, EXACT),
        (other, OTHER),
        (total - matched, MISSING),
    ], total, f'{matched:,} of {total:,} files matched ({matched / total:.1%})')

    if other / total <= 0.06:  # too thin a slice to carry its label in place
        ax.annotate(
            f'Other match: {other:,} files',
            xy=(matched, -0.26), xytext=(matched + total * 0.12, -0.55),
            color=MUTED, fontsize=9, va='center',
            arrowprops={'arrowstyle': '-', 'color': MUTED, 'linewidth': 1},
        )

    style(
        ax, total,
        'mzML files reconciled with Pan-ReDU metadata',
        f'{total:,} distinct files listed in the sources tables, across '
        f'{len(mapped):,} mapped collections (uniqueness counted per job)',
        nrows=1,
    )

    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in (EXACT, OTHER, MISSING)]
    ax.legend(
        handles,
        ['Exact basename match',
         'Other match (normalized names, agent-report rules)',
         'Files with no metadata'],
        loc='upper center', bbox_to_anchor=(0.5, -0.30), ncol=3, frameon=False,
        fontsize=9, labelcolor=MUTED,
    )
    save(fig, FILES_PLOT)


def plot_collections(cited, declared, redu_msv, mapped):
    """One bar over the cited collections, cut into how far each one got."""
    total = len(cited)
    linked = cited & declared
    described = linked & redu_msv
    hit = cited & mapped

    segments = [
        (len(hit), MAPPED, 'With at least one mapped file'),
        (len(described - hit), DESCRIBED,
         'Linked to a job and described by Pan-ReDU, no file matched'),
        (len(linked - described), LINKED,
         'Linked to a job, not described by Pan-ReDU'),
        (total - len(linked), MISSING, 'Cited only, no job linked'),
    ]

    fig, ax = plt.subplots(figsize=(10, 3.4))
    fig.patch.set_facecolor('#fcfcfb')
    ax.set_facecolor('#fcfcfb')

    stacked(ax, 0, [(value, color) for value, color, _ in segments], total,
            f'{len(hit):,} of {total:,} collections carry at least one mapped file '
            f'({len(hit) / total:.1%})')
    ax.set_ylim(0.55, -0.8)

    if len(hit) / total <= 0.06:  # too thin a slice to carry its label in place
        ax.annotate(
            f'Mapped: {len(hit):,} collections',
            xy=(len(hit), -0.26), xytext=(total * 0.12, -0.55),
            color=MUTED, fontsize=9, va='center',
            arrowprops={'arrowstyle': '-', 'color': MUTED, 'linewidth': 1},
        )

    style(
        ax, total,
        'MassIVE collections reached',
        f'The {total:,} collections the papers cite in merge_clean.csv, cut into '
        'how far each one got',
        nrows=1,
    )

    handles = [plt.Rectangle((0, 0), 1, 1, color=color) for _, color, _ in segments]
    ax.legend(
        handles, [label for _, _, label in segments],
        loc='upper center', bbox_to_anchor=(0.5, -0.30), ncol=2, frameon=False,
        fontsize=9, labelcolor=MUTED,
    )
    save(fig, COLLECTIONS_PLOT)


def main():
    _, declared = read_links()
    cited = cited_collections()
    stats, mapped = collect()

    redu = pd.read_csv(REDU_FILE, sep='\t', usecols=['ATTRIBUTE_DatasetAccession'])
    accessions = redu['ATTRIBUTE_DatasetAccession'].astype(str)
    redu_msv = set(accessions[accessions.str.startswith('MSV')])

    print(f"files: {stats['total']:,} distinct mzML across all jobs")
    print(f"  exact basename match          : {stats['exact']:,}")
    print(f"  other match (agent rules)     : {stats['other']:,}")
    print(f'collections cited in merge_clean: {len(cited):,}')
    print(f'  also linked in job_massive_llm: {len(cited & declared):,}')
    print(f'  in Pan-ReDU and job_massive_llm: {len(redu_msv & declared):,}')
    print(f'  with at least one mapped file : {len(mapped & cited):,}')

    plot_files(stats, mapped)
    plot_collections(cited, declared, redu_msv, mapped)


if __name__ == '__main__':
    main()
