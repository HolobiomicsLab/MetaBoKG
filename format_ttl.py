#!/usr/bin/env python3
"""
format_ttl.py

Recursively scans a directory for Turtle (.ttl) files,
formats them using RDFLib, and overwrites the originals
with a pretty-printed Turtle serialization.

Usage:
    python format_ttl.py [DIRECTORY]

If DIRECTORY is not provided, defaults to the current working directory.
"""
import os
import argparse
from rdflib import Graph
from otsrdflib import OrderedTurtleSerializer

def format_ttl_file(path):
    g = Graph()
    
    g.parse(path, format="turtle")
    serializer = OrderedTurtleSerializer(g)
    if path.startswith("Graph" + os.sep + "Schema"):
        #base = "http://metaboKG.com/schema/"
        base = f"http://metaboKG.com/schema/{path.split(os.sep)[-1][0:-4].lower()}/"
    elif path.startswith("Graph" + os.sep):
        base = f"http://metaboKG.com/data/{path.split(os.sep)[-1][0:-4].lower()}/"
    else:
        return

    with open(path, 'wb') as fp:
        serializer.serialize(fp, base=base)

def scan_and_format(directory):
    for root, dirs, files in os.walk(directory):
        for file in files:
            if file.lower().endswith(".ttl"):
                path = os.path.join(root, file)
                if 'old' in path or not path.startswith("Graph" + os.sep):
                    print(f"Skipping old file {path}")
                    continue
                try:
                    print(f"Formatting {path}")
                    format_ttl_file(path)
                except Exception as e:
                    print(f"Error formatting {path}: {e}")

def main():
    parser = argparse.ArgumentParser(description="Format Turtle (.ttl) files in a directory.")
    parser.add_argument(
        "directory",
        nargs="?",
        default='Graph',
        help="Target directory to scan for .ttl files (default: Graph folder)",
    )
    args = parser.parse_args()
    scan_and_format(args.directory)

if __name__ == "__main__":
    main()
