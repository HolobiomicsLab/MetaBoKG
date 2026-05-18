#!/usr/bin/env python3
"""Generate a draw.io XML diagram from MetaBoKG ontology using SPARQL CONSTRUCT.

Loads all graph data, runs a CONSTRUCT query to extract class→property→class
relations, then builds a draw.io diagram where classes are nodes (coloured and
grouped by data-type prefix) and properties are labelled arrows.
"""

import re
from collections import defaultdict
from pathlib import Path
from rdflib import Graph, RDFS


MAIN_CLASS: dict[str, str] = {
    "run":        "https://ns.inria.fr/metaboKG/schema/class/Run",
    "spectrum":   "http://purl.obolibrary.org/obo/MS_1000294",
    "scan":       "http://purl.obolibrary.org/obo/MS_1000441",
    "feature":    "https://ns.inria.fr/metaboKG/schema/class/Feature",
    "annotation": "https://ns.inria.fr/metaboKG/schema/class/MolecularAnnotation",  
    "results":"http://purl.obolibrary.org/obo/MS_1001405"
}

# ── Class remapping: merge certain classes into a single node ─────────
# Key → Value means "replace Key with Value" in both subject and object.
CLASS_REMAP: dict[str, str] = {
    "http://purl.obolibrary.org/obo/MS_1000579": "http://purl.obolibrary.org/obo/MS_1000294",   # MS1 spectrum → mass spectrum
    "http://purl.obolibrary.org/obo/MS_1000580": "http://purl.obolibrary.org/obo/MS_1000294",   # MSn spectrum → mass spectrum
    # All subclasses of MS:1002888 (confidence scores) → MS:1002888
    "https://ns.inria.fr/metaboKG/schema/class/CSI_FingerID_score":          "http://purl.obolibrary.org/obo/MS_1002888",
    "https://ns.inria.fr/metaboKG/schema/class/Canopus_score":               "http://purl.obolibrary.org/obo/MS_1002888",
    "https://ns.inria.fr/metaboKG/schema/class/Confidence_score_approximate": "http://purl.obolibrary.org/obo/MS_1002888",
    "https://ns.inria.fr/metaboKG/schema/class/Confidence_score_exact":      "http://purl.obolibrary.org/obo/MS_1002888",
    "https://ns.inria.fr/metaboKG/schema/class/MQScore":                     "http://purl.obolibrary.org/obo/MS_1002888",
    "https://ns.inria.fr/metaboKG/schema/class/MS2Query_score":              "http://purl.obolibrary.org/obo/MS_1002888",
    "https://ns.inria.fr/metaboKG/schema/class/Sirius_score":                "http://purl.obolibrary.org/obo/MS_1002888",
    "https://ns.inria.fr/metaboKG/schema/class/Tree_score":                  "http://purl.obolibrary.org/obo/MS_1002888",
    "https://ns.inria.fr/metaboKG/schema/class/Zodiac_score":                "http://purl.obolibrary.org/obo/MS_1002888",
}

# Build the list of main class URIs
main_class_uris = [f"<{uri}>" for uri in MAIN_CLASS.values()]
for key, val in CLASS_REMAP.items():
    if val in MAIN_CLASS['spectrum']:
        main_class_uris.append(f"<{key}>")  # Add confidence score class as main class

main_class_uris.remove(f"<{MAIN_CLASS['spectrum']}>")  # Remove the remapped class itself
main_classes_list = ",\n            ".join(main_class_uris)

SPARQL_CONSTRUCT = f"""
PREFIX owl:  <http://www.w3.org/2002/07/owl#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX MS:   <http://purl.obolibrary.org/obo/MS_>
PREFIX SIO:  <http://semanticscience.org/resource/SIO_>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX MSIO: <http://purl.obolibrary.org/obo/MSIO_>
PREFIX :     <https://ns.inria.fr/metaboKG/ontology#>

CONSTRUCT {{
    ?sClass ?p ?oClass .
    ?sClass rdfs:label ?sLabel .
    ?p rdfs:label ?pLabel .
    ?oClass rdfs:label ?oLabel .
    ?sClass rdfs:seeAlso ?s .
    ?oClass rdfs:seeAlso ?obj .
    
}}
WHERE {{
    ?s ?p ?obj .
    ?s a ?sClass .
    FILTER STRSTARTS(STR(?s), "https://ns.inria.fr/metaboKG/data/")
    FILTER (!STRSTARTS(STR(?sClass), "http://www.w3.org/ns/prov#"))

    ?sClass rdfs:label ?sLabel .
    OPTIONAL {{ ?p rdfs:label ?pLabel }}

    {{
        FILTER STRSTARTS(STR(?obj), "https://ns.inria.fr/metaboKG/data/")
        ?obj a ?oClass .
        FILTER (!STRSTARTS(STR(?oClass), "http://www.w3.org/ns/prov#"))
        ?oClass rdfs:label ?oLabel .
    }}
    
    # Filter to keep only edges where either subject class or object class is a main class
    FILTER (
        ?sClass IN (
            {main_classes_list}
        ) 
        || 
        ?oClass IN (
            {main_classes_list}
        )
    )
}}
"""


# Labels for remapped target URIs (in case they're not in the construct graph)
REMAP_LABELS: dict[str, str] = {
    "http://purl.obolibrary.org/obo/MS_1000294": "mass spectrum",
    "http://purl.obolibrary.org/obo/MS_1002888": "small molecule confidence measure",
}

# ── Class → type override (when seeAlso-based detection gives wrong type) ─
# Maps class URI → canonical type name.  Used when instances live under a
# different /data/{type}/ prefix than the group they belong to.
CLASS_TYPE_OVERRIDE: dict[str, str] = {
    "https://ns.inria.fr/metaboKG/schema/class/Run": "run",

}

# ── Ignored predicates (metadata, not real domain relations) ──────────
IGNORED_PREDICATES = {
    str(RDFS.label),
    str(RDFS.seeAlso),
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#type",
}

# ── Data-type prefix pattern ─────────────────────────────────────────
_TYPE_RE = re.compile(r"http://metaboKG\.com/data/(\w+)/")

# Canonical types and their display colours  (fill, stroke)
# Scientific color palette: muted, professional tones with good contrast
TYPE_COLOURS: dict[str, tuple[str, str]] = {
    "run":        ("#E3F2FD", "#1976D2"),   # light blue / medium blue
    "scan":       ("#F5F5F5", "#616161"),   # light grey / dark grey
    "spectrum":   ("#E8EAF6", "#3949AB"),   # light indigo / indigo
    "feature":    ("#F3E5F5", "#7B1FA2"),   # light purple / purple
    "annotation": ("#FFF3E0", "#EF6C00"),   # light amber / dark orange
    "results":    ("#E8F5E9", "#388E3C"),   # light green / green
}
DEFAULT_COLOUR = ("#FAFAFA", "#757575")     # very light grey / medium grey fallback

EDGE_PALETTE = [
    "#1565C0", "#C62828", "#2E7D32", "#E65100", "#6A1B9A",
    "#00695C", "#AD1457", "#33691E", "#283593", "#795548",
    "#00838F", "#4527A0", "#BF360C", "#1B5E20", "#D84315",
]

# ── Helpers ───────────────────────────────────────────────────────────

def _local_name(uri: str) -> str:
    return uri.rsplit("/", 1)[-1].rsplit("#", 1)[-1]


def escape_xml(s: str) -> str:
    return (s.replace("&", "&amp;")
             .replace("<", "&lt;")
             .replace(">", "&gt;")
             .replace('"', "&quot;"))


# ── Graph loading ─────────────────────────────────────────────────────

def load_graph() -> Graph:
    """Load all TTL, OWL, and RDF files from the project into an rdflib Graph."""
    g = Graph()
    base = Path(".")

    sources = [
        (base / "Ontology", "*.ttl"),
        (base / "Ontology", "*.owl"),
        (base / "Graph", "**/*.ttl"),
    ]

    for directory, pattern in sources:
        if not directory.exists():
            continue
        for f in directory.glob(pattern):
            fmt = "xml" if f.suffix in (".owl", ".rdf") else "turtle"
            try:
                g.parse(str(f), format=fmt)
            except Exception as e:
                print(f"  ⚠ skipped {f}: {e}")

    print(f"Loaded {len(g)} triples from data files")
    return g


def run_construct(g: Graph) -> Graph:
    """Run the SPARQL CONSTRUCT query and return the result graph."""
    result = g.query(SPARQL_CONSTRUCT)
    cg = Graph()
    for triple in result:
        cg.add(triple)  # type: ignore[arg-type]
    print(f"CONSTRUCT produced {len(cg)} triples")
    return cg


# ── Relation extraction ──────────────────────────────────────────────

def _detect_type(construct_g: Graph, class_uri: str) -> str:
    """Detect the data-type of a class from its rdfs:seeAlso instance URIs.

    The instance URIs follow the pattern https://ns.inria.fr/metaboKG/data/{type}/…
    We pick the most frequent type among all seeAlso values.
    Falls back to CLASS_TYPE_OVERRIDE when the heuristic gives 'unknown'.
    """
    # Check explicit override first
    #if class_uri in CLASS_TYPE_OVERRIDE:
    #    return CLASS_TYPE_OVERRIDE[class_uri]

    counts: dict[str, int] = defaultdict(int)
    from rdflib import URIRef
    for obj in construct_g.objects(URIRef(class_uri), RDFS.seeAlso):
        #print(class_uri, "seeAlso", obj)
        m = _TYPE_RE.match(str(obj))
        if m:
            counts[m.group(1).lower()] += 1
    if not counts:
        return "unknown"
    return max(counts, key=counts.get)  # type: ignore[arg-type]


def extract_relations(construct_g: Graph):
    """Parse the construct graph to extract classes, their types, and edges.

    The construct graph contains direct triples:
      ?sClass ?p ?oClass         (the actual relation)
      ?sClass rdfs:label ?sLabel
      ?oClass rdfs:label ?oLabel
      ?p      rdfs:label ?pLabel
      ?sClass rdfs:seeAlso ?s    (instance URI → determines type)

    Returns
    -------
    classes : dict[str, dict]
        URI → {"label": str, "type": str}
    relations : set of (s_uri, p_uri, p_label, o_uri)
    """
    classes: dict[str, dict] = {}
    relations: set[tuple[str, str, str, str]] = set()

    # Collect all labels first
    labels: dict[str, str] = {}
    for s, o in construct_g.subject_objects(RDFS.label):
        labels[str(s)] = str(o)

    # Walk every triple and keep only "real" property links
    for s, p, o in construct_g:
        p_str = str(p)
        s_str = str(s)
        o_str = str(o)

        # Skip metadata predicates
        if p_str in IGNORED_PREDICATES:
            continue

        # Both subject and object must have a label (i.e. they are classes)
        s_label = labels.get(s_str)
        o_label = labels.get(o_str)
        if not s_label or not o_label:
            continue

        # Apply class remapping
        orig_s = s_str
        orig_o = o_str
        s_str = CLASS_REMAP.get(s_str, s_str)
        o_str = CLASS_REMAP.get(o_str, o_str)

        # For remapped URIs, use REMAP_LABELS first, then graph labels, then orig.
        if s_str != orig_s:
            s_label = REMAP_LABELS.get(s_str) or labels.get(s_str) or s_label
        if o_str != orig_o:
            o_label = REMAP_LABELS.get(o_str) or labels.get(o_str) or o_label

        # Skip self-loops created by remapping
        if s_str == o_str:
            continue

        # Property label
        p_label = labels.get(p_str, _local_name(p_str))

        # Register classes (use first-seen label and merge types via seeAlso)
        if s_str not in classes:
            # detect type from original URI as well (seeAlso may be on orig)
            dtype = _detect_type(construct_g, orig_s)
            if dtype == "unknown":
                dtype = _detect_type(construct_g, s_str)
            classes[s_str] = {"label": s_label, "type": dtype}
        if o_str not in classes:
            dtype = _detect_type(construct_g, orig_o)
            if dtype == "unknown":
                dtype = _detect_type(construct_g, o_str)
            classes[o_str] = {"label": o_label, "type": dtype}

        relations.add((s_str, p_str, p_label, o_str))

    return classes, relations


# ── Diagram builder ──────────────────────────────────────────────────

def _edge_color(prop_uri: str, prop_idx: dict[str, int]) -> str:
    if prop_uri not in prop_idx:
        prop_idx[prop_uri] = len(prop_idx)
    return EDGE_PALETTE[prop_idx[prop_uri] % len(EDGE_PALETTE)]


# ── Main (central) classes per type group ─────────────────────────────
# Each group can have one or more "main" classes that are placed outside the
# satellite grid.  They are also used for inter-group edge filtering.
MAIN_CLASS: dict[str, str] = {
    "run":        "https://ns.inria.fr/metaboKG/schema/class/Run",
    "spectrum":   "http://purl.obolibrary.org/obo/MS_1000294",
    "scan":       "http://purl.obolibrary.org/obo/MS_1000441",
    "feature":    "https://ns.inria.fr/metaboKG/schema/class/Feature",
    "annotation": "https://ns.inria.fr/metaboKG/schema/class/MolecularAnnotation",  
    "results":"http://purl.obolibrary.org/obo/MS_1001405"
}

# ── Fixed group-centre positions (matching the reference photo) ───────
#   Top-centre:    Scan
#   Left:          Run
#   Centre:        Spectrum (largest group, bottom-centre)
#   Right-centre:  Feature
#   Far right:     Annotation
GROUP_CENTERS: dict[str, tuple[int, int]] = {
    "scan":       ( 0,  200),
    "run":        ( 0,  0),
    "spectrum":   ( 800, 0),
    "feature":    (800,  200),
    "annotation": (1600, 0),
    "results": (1600, 200),
}

# Direction where the satellite grid is placed relative to the main node.
# "above" = grid above main, "below" = grid below main,
# "left" = grid left of main, "right" = grid right of main.
GROUP_GRID_DIR: dict[str, str] = {
    "scan":       "below",
    "run":        "above",
    "spectrum":   "above",
    "feature":    "below",
    "annotation": "above",
    "results": "below",
}


import math as _math

def _group_grid_layout(
    uris: list[str],
    main_uri: str | None,
    cx: float,
    cy: float,
    node_w: int,
    node_h: int,
    grid_dir: str = "above",
) -> dict[str, tuple[int, int]]:
    """Place satellites in a compact rectangular grid; main node on the opposite side.

    *grid_dir* controls where the satellite grid sits relative to the main node:
      "above" → grid above, main below
      "below" → grid below, main above
      "left"  → grid to the left, main to the right
      "right" → grid to the right, main to the left
    """
    positions: dict[str, tuple[int, int]] = {}

    gap_x = node_w + 10   # horizontal cell pitch (tight)
    gap_y = node_h + 10   # vertical cell pitch (tight)

    # Separate main from satellites
    satellites = [u for u in uris if u != main_uri]

    n = len(satellites)

    # If only main and no satellites, just place main at centre
    if n == 0:
        if main_uri and main_uri in uris:
            positions[main_uri] = (int(cx - node_w / 2), int(cy - node_h / 2))
        return positions

    # Determine grid dimensions based on direction
    if grid_dir in ("left", "right"):
        # Prefer tall (more rows, fewer columns)
        rows = _math.ceil(_math.sqrt(n * 1))
        cols = _math.ceil(n / rows)
    else:
        # Prefer wider (more columns, fewer rows)
        cols = _math.ceil(_math.sqrt(n * 1))
        rows = _math.ceil(n / cols)

    grid_w = cols * gap_x
    grid_h = rows * gap_y

    # Position the grid and main node based on direction
    margin = gap_y * 1.5  # gap between grid and main node

    if grid_dir == "above":
        # Grid centred above cx,cy; main below grid
        grid_x0 = cx - grid_w / 2
        grid_y0 = cy - grid_h - margin / 2
        main_x = cx - node_w / 2
        main_y = cy + margin / 2
    elif grid_dir == "below":
        # Grid centred below cx,cy; main above grid
        grid_x0 = cx - grid_w / 2
        grid_y0 = cy + margin / 2
        main_x = cx - node_w / 2
        main_y = cy - node_h - margin / 2
    elif grid_dir == "left":
        # Grid to the left; main to the right
        grid_x0 = cx - grid_w - margin / 2
        grid_y0 = cy - grid_h / 2
        main_x = cx + margin / 2
        main_y = cy - node_h / 2
    elif grid_dir == "right":
        # Grid to the right; main to the left
        grid_x0 = cx + margin / 2
        grid_y0 = cy - grid_h / 2
        main_x = cx - node_w - margin / 2
        main_y = cy - node_h / 2
    else:
        # Default: grid above
        grid_x0 = cx - grid_w / 2
        grid_y0 = cy - grid_h - margin / 2
        main_x = cx - node_w / 2
        main_y = cy + margin / 2

    for i, uri in enumerate(satellites):
        row = i // cols
        col = i % cols
        x = grid_x0 + col * gap_x
        y = grid_y0 + row * gap_y
        positions[uri] = (int(x), int(y))

    # Place main node
    if main_uri and main_uri in uris:
        positions[main_uri] = (int(main_x), int(main_y))

    return positions


# ── Types to exclude entirely from the diagram ───────────────────────
IGNORED_TYPES: set[str] = {"source"}


def build_diagram(classes: dict[str, dict], relations: set) -> str:
    """Build draw.io XML with classes grouped by type in a compact grid layout.

    Layout follows the reference picture:
      top-centre = Scan, left = Run, centre-bottom = Spectrum,
      right-centre = Feature, far-right = Annotation.
    The main class of each group sits in the centre of its grid.
    """

    # ── Group classes by type (skip ignored types) ──
    TYPE_ORDER = ["scan", "run", "spectrum", "feature", "annotation", "results"]
    groups: dict[str, list[str]] = defaultdict(list)
    for uri, info in classes.items():
        if info["type"] in IGNORED_TYPES:
            continue
        groups[info["type"]].append(uri)
    for t in groups:
        groups[t].sort(key=lambda u: classes[u]["label"].lower())

    # ── Layout constants ──
    CLASS_W = 160
    CLASS_H = 40

    positions: dict[str, tuple[int, int]] = {}

    for t in TYPE_ORDER:
        uris = groups.pop(t, [])
        if not uris:
            continue
        cx, cy = GROUP_CENTERS.get(t, (1800, 1500))
        main_uri = MAIN_CLASS.get(t)
        gdir = GROUP_GRID_DIR.get(t, "above")
        positions.update(
            _group_grid_layout(uris, main_uri, cx, cy, CLASS_W, CLASS_H, gdir)
        )

    # Any remaining unknown-type classes
    unknown_uris = []
    for t in sorted(groups):
        unknown_uris.extend(groups[t])
    if unknown_uris:
        positions.update(
            _group_grid_layout(unknown_uris, None, 1800, 3400, CLASS_W, CLASS_H)
        )

    # Page size: encompass all nodes with padding
    all_x = [p[0] for p in positions.values()]
    all_y = [p[1] for p in positions.values()]
    page_w = max(827, max(all_x, default=0) + CLASS_W + 200)
    page_h = max(1169, max(all_y, default=0) + CLASS_H + 200)

    cell_id = 2
    id_map: dict[str, str] = {}
    lines: list[str] = []

    lines.append(
        f'<mxGraphModel dx="1824" dy="991" grid="1" gridSize="10" guides="1" '
        f'tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" '
        f'pageWidth="{page_w}" pageHeight="{page_h}" math="0" shadow="0">'
    )
    lines.append("  <root>")
    lines.append('    <mxCell id="0" />')
    lines.append('    <mxCell id="1" parent="0" />')

    # ── Edge filtering rules ──
    # - Same type group: show ALL predicates between any nodes
    # - Different type groups: show ONLY predicates between main nodes
    main_uris = set(MAIN_CLASS.values())

    def _type_of(uri: str) -> str:
        info = classes.get(uri)
        return info["type"] if info else "unknown"

    # ── Aggregate edges: (sClass, oClass) → [prop_labels], first_prop_uri ──
    edge_map: dict[tuple[str, str], tuple[list[str], str]] = {}
    for s_uri, p_uri, p_label, o_uri in relations:
        s_type = _type_of(s_uri)
        o_type = _type_of(o_uri)

        if s_type == o_type:
            # Intra-group: show all edges
            pass
        else:
            # Inter-group: only between main nodes
            if s_uri not in main_uris or o_uri not in main_uris:
                continue
        key = (s_uri, o_uri)
        if key not in edge_map:
            edge_map[key] = ([], p_uri)
        edge_map[key][0].append(p_label)

    # ── First pass: assign cell IDs to all class nodes ──
    for uri, info in classes.items():
        dtype = info["type"]
        if dtype in IGNORED_TYPES:
            continue
        cid = str(cell_id)
        id_map[uri] = cid
        cell_id += 1

    # ── Draw edges FIRST (so they appear behind nodes) ──
    for (s_uri, o_uri), (p_labels, first_p_uri) in edge_map.items():
        if s_uri not in id_map or o_uri not in id_map:
            continue
        eid = str(cell_id)
        cell_id += 1
        unique_labels = list(dict.fromkeys(p_labels))
        combined = escape_xml(", ".join(unique_labels))
        style = (
            "edgeStyle=orthogonalEdgeStyle;rounded=1;orthogonalLoop=1;"
            "jettySize=auto;html=1;"
            "strokeColor=#546E7A;strokeWidth=1.5;"
            "endArrow=classic;endFill=1;"
            "fontSize=8;fontColor=#37474F;labelBackgroundColor=#FFFFFF;"
        )
        lines.append(
            f'    <mxCell id="{eid}" value="{combined}" '
            f'style="{style}" edge="1" parent="1" '
            f'source="{id_map[s_uri]}" target="{id_map[o_uri]}">'
        )
        lines.append('      <mxGeometry relative="1" as="geometry" />')
        lines.append("    </mxCell>")

    # ── Draw nodes SECOND (so they appear on top of edges) ──
    for uri, info in classes.items():
        label = info["label"]
        dtype = info["type"]
        if dtype in IGNORED_TYPES:
            continue
        fill, stroke = TYPE_COLOURS.get(dtype, DEFAULT_COLOUR)
        cid = id_map[uri]  # Use pre-assigned ID
        x, y = positions.get(uri, (0, 0))
        style = (
            f"rounded=1;whiteSpace=wrap;html=1;fillColor={fill};"
            f"strokeColor={stroke};fontStyle=1;fontSize=11;"
            f"arcSize=20;shadow=0;"
        )
        lines.append(
            f'    <mxCell id="{cid}" value="{escape_xml(label)}" '
            f'style="{style}" vertex="1" parent="1">'
        )
        lines.append(
            f'      <mxGeometry x="{x}" y="{y}" width="{CLASS_W}" '
            f'height="{CLASS_H}" as="geometry" />'
        )
        lines.append("    </mxCell>")

    lines.append("  </root>")
    lines.append("</mxGraphModel>")
    return "\n".join(lines)


# ── Main ──────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("Loading graph …")
    g = load_graph()

    print("Running CONSTRUCT query …")
    construct_g = run_construct(g)

    # Persist the construct result for inspection
    construct_g.serialize("class_restriction.ttl", format="turtle")
    print("Saved construct result → class_restriction.ttl")

    print("Extracting relations …")
    classes, relations = extract_relations(construct_g)
    print(f"Found {len(classes)} classes and {len(relations)} unique relations")

    for t in ["run", "scan", "spectrum", "feature", "annotation", "results", "unknown"]:
        count = sum(1 for c in classes.values() if c["type"] == t)
        if count:
            print(f"  {t}: {count} classes")

    print("Building diagram …")
    xml = build_diagram(classes, relations)

    with open("metabokg_diagram.drawio", "w", encoding="utf-8") as f:
        f.write(xml)
    print("Diagram written → metabokg_diagram.drawio")
