# MetaBoKG

MetaBoKG is a project dedicated to building a metabolomic feature-based ontology and a platform for creating and storing RDF graphs based on this ontology. The goal of MetaBoKG is to facilitate the integration, storage, and querying of metabolomics data through semantic web technologies, leveraging a structured ontology and linked data principles.

## Project Overview

The MetaBoKG project includes the following core components:

1. **Ontology Development**: A custom ontology designed to represent metabolomic features and their relationships, providing a formal structure for metabolomics data in RDF format. This ontology is a foundational piece for semantic annotations and for organizing metabolomics data in a knowledge graph.

2. **RDF Graph Generation**: Tools to convert metabolomics data from standard formats (MzTab and MGF files) into RDF graphs that align with the ontology. The RDF graphs enable advanced querying, data interoperability, and integration with other datasets and ontologies.

3. **RDF Store**: A Dockerized OpenLink Virtuoso instance for storing the generated RDF graphs and serving a SPARQL endpoint.

## Components

### 1. Ontology

The ontology is under development and is specifically designed for metabolomics data. It aims to represent metabolomic features, relationships, and other relevant concepts, providing a structured format for storing and querying metabolomics information.

### 2. Python Scripts for RDF Conversion

Python scripts convert metabolomics data into RDF graphs that adhere to the metabolomic ontology, using morph-kgc with RML mappings. They:

- Parse source files (GNPS job exports, ReDU metadata).
- Map parsed data to ontology terms.
- Generate RDF triples and populate per-job knowledge graphs.

### 3. Dockerized RDF Store

OpenLink Virtuoso 7 is run via `docker-compose.virtuoso.yml`. It mounts the materialized TTLs, project schema, and external ontologies, and exposes a SPARQL endpoint at `http://localhost:8890/sparql`.

## Future Roadmap

- **Complete Ontology Development**: Finalize the metabolomic ontology for efficient representation of metabolomics data.
- **Map MetaboLights (MTBLS) studies**: Extend the RML mappings to ingest MTBLS MzTab files into the knowledge graph.
- **Map Metabolomics Workbench (MW) studies**: Extend the RML mappings to ingest MW analyses into the knowledge graph.

## Getting Started

### Prerequisites

- **Docker** (to run the Virtuoso RDF store)
- **Python 3.8+** (for the RDF conversion scripts)
- **uv** (Python package manager — install from <https://docs.astral.sh/uv/>)

### Setup Instructions

1. **Clone the Repository**:

   ```bash
   git clone https://github.com/yourusername/MetaBoKG.git
   cd MetaBoKG
   ```

2. **Install Python Dependencies**:

   ```bash
   uv sync
   ```

3. **Run the RDF Conversion Script**:

   ```bash
   uv run python mapping/script.py
   ```

   Materialized graphs are written under `mapping/kg/`.

4. **Serve the ontology locally** (optional):

   From the repository root:

   ```bash
   python3 -m http.server 8000
   ```

   Then open <http://localhost:8000/> to browse ontology and graph files.

## Running Virtuoso for SPARQL

The repo ships a `docker-compose.virtuoso.yml` that runs OpenLink Virtuoso 7 and mounts the three RDF directories of the project read-only.

| Host                | Container    | Contents                                                          |
|---------------------|--------------|-------------------------------------------------------------------|
| `mapping/kg/`       | `/data`      | morph-kgc materialized TTLs (one per GNPS job, MTBLS, MW, ReDU)   |
| `Graph/Schema/`     | `/schema`    | Project schema (`class.ttl`, `property.ttl`, reDU mappings, ...)  |
| `Ontology/`         | `/ontology`  | External ontologies (`sio.owl`, `envo.owl`, `ncbitaxon.owl`, ...) |

### 1. Start the container

```bash
docker compose -f docker-compose.virtuoso.yml up -d
```

The SPARQL endpoint is at <http://localhost:8890/sparql>, ISQL on port 1111. State persists in the `virtuoso-db` named volume.

### 2. Load TTL / OWL after running morph-kgc

After `python mapping/script.py` regenerates files under `mapping/kg/`, queue all three directories into named graphs and run the loader:

```bash
docker exec -i metabokg-virtuoso isql 1111 dba dba <<'SQL'
ld_dir('/data',     '*.ttl', 'https://ns.inria.fr/metaboKG/graph/main');
ld_dir('/schema',   '*.ttl', 'https://ns.inria.fr/metaboKG/graph/schema');
ld_dir('/ontology', '*.ttl', 'https://ns.inria.fr/metaboKG/graph/ontology');
ld_dir('/ontology', '*.owl', 'https://ns.inria.fr/metaboKG/graph/ontology');
rdf_loader_run();
checkpoint;
SELECT ll_state, count(*) FROM DB.DBA.LOAD_LIST GROUP BY ll_state;
SQL
```

Notes:

- `.obo` files (e.g. `Ontology/classyfire.obo`) are not RDF and must be converted to Turtle/OWL first.
- `rdf_loader_run()` blocks until all queued files complete — for the full GNPS set expect several minutes. Don't Ctrl-C; to watch progress, open a second ISQL session and re-run the `SELECT ll_state, count(*) ...` query.
- States in `DB.DBA.LOAD_LIST`: `0` queued, `1` in progress, `2` loaded. To reset rows stuck at `1` after an aborted run: `UPDATE DB.DBA.LOAD_LIST SET ll_state = 0, ll_started = NULL WHERE ll_state = 1;`.

### 3. Re-load after a fresh materialization

`ld_dir` does not deduplicate against previous loads. To rebuild only the data graph (keeping schema/ontology in place):

```bash
docker exec -i metabokg-virtuoso isql 1111 dba dba <<'SQL'
SPARQL CLEAR GRAPH <https://ns.inria.fr/metaboKG/graph/main>;
DELETE FROM DB.DBA.LOAD_LIST WHERE ll_graph = 'https://ns.inria.fr/metaboKG/graph/main';
ld_dir('/data', '*.ttl', 'https://ns.inria.fr/metaboKG/graph/main');
rdf_loader_run();
checkpoint;
SQL
```

To wipe everything and start fresh: `docker compose -f docker-compose.virtuoso.yml down -v && docker compose -f docker-compose.virtuoso.yml up -d`.

### 4. Query

```bash
FUSEKI_URL=http://localhost:8890 python test/query_metabokg.py
```

The script POSTs to `$FUSEKI_URL/sparql` — the env var name is a Fuseki holdover; it works against any SPARQL endpoint.

### Editing mounts on an existing volume

Virtuoso generates `virtuoso.ini` from env vars **only on first boot** and reads it from the persistent `/database` volume on every subsequent start. If you add a new mount after the volume already exists, `DirsAllowed` won't pick it up. Patch the ini in place:

```bash
docker exec metabokg-virtuoso sh -c \
  "sed -i 's|^DirsAllowed.*|DirsAllowed = ., /opt/virtuoso-opensource/share/virtuoso/vad, /data, /schema, /ontology|' /database/virtuoso.ini"
docker restart metabokg-virtuoso
```

## Contributing

Contributions are welcome! If you’d like to contribute to the ontology, Python scripts, or RML mappings, please open a pull request or start a discussion in the repository.

## License

This project is licensed under the MIT License.

## Contact

For questions or feedback, please contact Matthieu Feraud (mailto:matthieuferaud31@gmail.com).
