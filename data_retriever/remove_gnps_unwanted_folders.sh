#!/usr/bin/env bash

set -euo pipefail

BASE_DIR="/home/matthieu/Documents/ICN/MetaBoKG/data_retriever/gnps_jobs"

# Folders to delete at level: /gnps_jobs/*/*/<folder>
DEL_1="gnps_molecular_network_graphml"
DEL_2="gnps_molecular_network_iin_collapse_graphml"
DEL_3="networkedges_selfloop"
DEL_4="networking_pairs_results_file_filtered"
DEL_5="qiime2_output"
#DEL_6="clusterinfo_summary"
#DEL_7="DB_analogresult"
#DEL_8="DB_result"

DRY_RUN=false
if [[ "${1:-}" == "--dry-run" ]]; then
  DRY_RUN=true
fi

find "$BASE_DIR" -mindepth 3 -maxdepth 3 -type d -print0 |
while IFS= read -r -d '' dir; do
  name="$(basename "$dir")"

  case "$name" in
    "$DEL_1"|"$DEL_2"|"$DEL_3"|"$DEL_4"|"$DEL_5")
      if $DRY_RUN; then
        printf '[DRY RUN] Would remove: %s\n' "$dir"
      else
        rm -rf -- "$dir"
        printf 'Removed: %s\n' "$dir"
      fi
      ;;
    *)
      continue
      ;;
  esac
done

printf 'Done.\n'
