#!/usr/bin/env python3
"""format_ttl.py

Formats Turtle (.ttl) files using RDFLib and overwrites the originals
with a pretty-printed Turtle serialization.

You can pass one or more paths (files and/or directories). Directories are
scanned recursively.

Usage:
    python format_ttl.py                # defaults to ./Graph
    python format_ttl.py Graph          # scan directory
    python format_ttl.py Graph/A.ttl    # format a single file
    python format_ttl.py Graph test     # multiple targets
"""
import os
import argparse
from rdflib import Graph
from otsrdflib import OrderedTurtleSerializer

def infer_base_iri(path: str) -> str | None:
    """Infer a base IRI.

    Rules (in priority order):
    - If 'mapping' is a substring of the path (case-insensitive):
        https://ns.inria.fr/metaboKG/mapping/
    - Graph/Schema/*.ttl:
        https://ns.inria.fr/metaboKG/schema/<name>/
    - Graph/*.ttl:
        https://ns.inria.fr/metaboKG/data/<name>/

    If no rule matches, returns None.
    """
    cwd = os.path.abspath(os.getcwd())
    abs_path = os.path.abspath(path)
    rel_path = os.path.relpath(abs_path, start=cwd)

    # Normalize separators for the prefix checks.
    rel_path_norm = rel_path.replace(os.sep, "/")

    if "mapping" in rel_path_norm.lower():
        return "https://ns.inria.fr/metaboKG/mapping/"

    filename = os.path.basename(path)
    name = os.path.splitext(filename)[0].lower()

    if rel_path_norm.startswith("Graph/Schema/"):
        return f"https://ns.inria.fr/metaboKG/schema/{name}/"
    if rel_path_norm.startswith("Graph/"):
        return f"https://ns.inria.fr/metaboKG/data/{name}/"
    return None

def format_ttl_file(path):
    g = Graph()
    
    g.parse(path, format="turtle")
    serializer = OrderedTurtleSerializer(g)
    base = infer_base_iri(path)

    # If we can't determine a base, skip formatting.
    #if not base:
    #    print(f"Skipping (no base inferred) {path}")
    #    return

    with open(path, 'wb') as fp:
        serializer.serialize(fp, base=base)

def iter_ttl_files(target: str):
    """Yield .ttl files from a file or directory target."""
    target = os.path.expanduser(target)
    if os.path.isdir(target):
        for root, _dirs, files in os.walk(target):
            for file in files:
                if file.lower().endswith(".ttl"):
                    yield os.path.join(root, file)
    else:
        # If it's a file (or non-existent), only yield when it looks like a ttl file.
        if target.lower().endswith(".ttl"):
            yield target

def scan_and_format(directory):
    for root, dirs, files in os.walk(directory):
        for file in files:
            if file.lower().endswith(".ttl"):
                path = os.path.join(root, file)
                if 'old' in path:
                    print(f"Skipping old file {path}")
                    continue
                try:
                    print(f"Formatting {path}")
                    format_ttl_file(path)
                except Exception as e:
                    print(f"Error formatting {path}: {e}")

def format_targets(targets):
    for target in targets:
        any_found = False
        for path in iter_ttl_files(target):
            any_found = True
            if 'old' in path:
                print(f"Skipping old file {path}")
                continue
            try:
                print(f"Formatting {path}")
                format_ttl_file(path)
            except Exception as e:
                print(f"Error formatting {path}: {e}")

        if not any_found:
            print(f"No .ttl files found for target: {target}")

def main():
    parser = argparse.ArgumentParser(
        description="Format Turtle (.ttl) files from one or more file/directory paths."
    )
    parser.add_argument(
        "paths",
        nargs="*",
        default=["Graph"],
        help="One or more files/directories to format (default: Graph)",
    )
    args = parser.parse_args()
    format_targets(args.paths)

if __name__ == "__main__":
    main()
