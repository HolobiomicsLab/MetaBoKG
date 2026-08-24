-- MetaBoKG schema bootstrap.
--
-- The OpenLink Virtuoso image runs every .sh / .sql file in /initdb.d once,
-- at initial database creation. This script loads the project schema (which
-- declares owl:inverseOf between MBS:annotation / MBS:collectionID and their
-- MBS:*Of counterparts) and the SIO ontology into Virtuoso, and registers both
-- graphs as the 'owl' inference rule set, so that per-query OWL inference
-- works out of the box (for the MBS and SIO owl:inverseOf axioms alike):
--
--     define input:inference "owl"
--     SELECT ... WHERE { ?s MBS:collectionIDOf ?o }
--     SELECT ... WHERE { ?attr SIO:000009 ?prot }   -- inverse of SIO:000008
--
-- Virtuoso has no global default inference scope (set_quad_oi_scope does not
-- exist in the open-source build); queries must carry the pragma, or use the
-- inverse triples materialized by mapping/load_to_virtuoso.py
-- (MBS:annotationOf, MBS:collectionIDOf) which are visible without a pragma.

-- ld_dir('/schema', '*.ttl', 'https://ns.inria.fr/metaboKG/graph/schema');
-- ld_dir('/ontology', 'sio.owl', 'https://ns.inria.fr/metaboKG/graph/ontology');
-- rdf_loader_run();
-- rdfs_rule_set('owl', 'https://ns.inria.fr/metaboKG/graph/schema');
-- rdfs_rule_set('owl', 'https://ns.inria.fr/metaboKG/graph/ontology');
-- checkpoint;

ld_dir('/data',     '*.ttl', 'https://ns.inria.fr/metaboKG/graph/main');
ld_dir('/schema',   '*.ttl', 'https://ns.inria.fr/metaboKG/graph/schema');
ld_dir('/ontology', '*.ttl', 'https://ns.inria.fr/metaboKG/graph/ontology');
ld_dir('/ontology', '*.owl', 'https://ns.inria.fr/metaboKG/graph/ontology');
rdf_loader_run();
rdfs_rule_set('owl', 'https://ns.inria.fr/metaboKG/graph/schema');
rdfs_rule_set('owl', 'https://ns.inria.fr/metaboKG/graph/ontology');
checkpoint;