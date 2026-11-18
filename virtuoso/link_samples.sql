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
-- spectrum_match.ttl output: gzipped N-Triples parts (mapping.script --source spectrum-match-kg)
ld_dir('/data',     '*.nt.gz', 'https://ns.inria.fr/metaboKG/graph/main');
ld_dir('/schema',   '*.ttl', 'https://ns.inria.fr/metaboKG/graph/schema');
ld_dir('/ontology', '*.ttl', 'https://ns.inria.fr/metaboKG/graph/ontology');
ld_dir('/ontology', '*.owl', 'https://ns.inria.fr/metaboKG/graph/ontology');
rdf_loader_run();
rdfs_rule_set('owl', 'https://ns.inria.fr/metaboKG/graph/schema');
rdfs_rule_set('owl', 'https://ns.inria.fr/metaboKG/graph/ontology');

-- GNPS spectrum -> sample.
--
-- The GNPS-side spectrum is the clustered MSn spectrum of a molecular
-- networking job (MS:1000580, MN_GPNS.ttl) or the consensus spectrum of an
-- FBMN feature (MS:1003067, FBMN_GNPS.ttl); both are keyed on the task USI,
-- so they are the GNPS spectra of spectrum_match.ttl. There it is matched
-- (SIO:000482) to a MASSIVE spectrum, member of a raw file whose IRI is the one
-- PanRedu.ttl derives from its sample. The derivation chain then runs
--   molecular annotation -> [spectrum cluster ->] GNPS spectrum -> sample.
-- log_enable(2, 1): row-by-row autocommit with transaction logging off. Each
-- inserted triple commits on its own, so no single transaction outgrows
-- TransactionAfterImageLimit ([Parameters], ~50 MB by default), and nothing is
-- written to virtuoso.trx; the checkpoint below makes the result durable.
-- (The limit itself can be raised with VIRT_Parameters_TransactionAfterImageLimit
-- in docker-compose.virtuoso.yml, for updates sent through the SPARQL endpoint.)
log_enable(2, 1);
-- Both inserts go through SQL (INSERT SOFT into DB.DBA.RDF_QUAD over a SPARQL
-- derived table) rather than SPARQL INSERT: a SPARQL INSERT ... WHERE collects
-- its triples in a hash dictionary capped at 2,097,150 entries ("D1CTX: Hash
-- dictionary is full"), which both links exceed. valmode "LONG" returns the
-- IRI_IDs themselves; SOFT skips quads already present.
INSERT SOFT DB.DBA.RDF_QUAD (G, S, P, O)
SELECT iri_to_id ('https://ns.inria.fr/metaboKG/graph/main'), t.gnps_spectrum,
       iri_to_id ('http://www.w3.org/ns/prov#wasDerivedFrom'), t.sample
FROM (SPARQL
  define output:valmode "LONG"
  PREFIX prov: <http://www.w3.org/ns/prov#>
  PREFIX SIO: <http://semanticscience.org/resource/SIO_>
  PREFIX MS: <http://purl.obolibrary.org/obo/MS_>
  SELECT DISTINCT ?gnps_spectrum ?sample
  WHERE {
    GRAPH <https://ns.inria.fr/metaboKG/graph/main> {
      VALUES ?spectrum_type { MS:1000580 MS:1003067 }
      ?gnps_spectrum a ?spectrum_type ;
                     SIO:000482 ?massive_spectrum .
      ?file prov:hadMember ?massive_spectrum ;
            prov:wasDerivedFrom ?sample .
      ?sample a SIO:001050 .
    }
  }) AS t;

-- Metabolomics Workbench / MetaboLights annotation -> sample.
--
-- MW.ttl and MTBLS.ttl already give the chain
--   molecular annotation -> feature -> source file (mwTab / MAF)
--   -> raw file -> sample,
-- whose last hop comes from PanRedu.ttl: the raw file IRI is keyed on the same
-- Pan-ReDU USI on both sides. The source file is derived from every raw file
-- of its analysis / assay, so each annotation is linked to every sample of
-- that analysis (no per-sample abundance without mapping.script --abundance).
-- The raw file type (MS:1003083) keeps GNPS out: there the feature derives
-- from a consensus spectrum, linked to the sample by the insert above.
INSERT SOFT DB.DBA.RDF_QUAD (G, S, P, O)
SELECT iri_to_id ('https://ns.inria.fr/metaboKG/graph/main'), t.annotation,
       iri_to_id ('http://www.w3.org/ns/prov#wasDerivedFrom'), t.sample
FROM (SPARQL
  define output:valmode "LONG"
  PREFIX prov: <http://www.w3.org/ns/prov#>
  PREFIX SIO: <http://semanticscience.org/resource/SIO_>
  PREFIX MS: <http://purl.obolibrary.org/obo/MS_>
  PREFIX MBS: <https://ns.inria.fr/metaboKG/schema/>
  SELECT DISTINCT ?annotation ?sample
  WHERE {
    GRAPH <https://ns.inria.fr/metaboKG/graph/main> {
      ?annotation a MBS:MolecularAnnotation ;
                  prov:wasDerivedFrom ?feature .
      ?feature a MBS:Feature ;
               prov:wasDerivedFrom ?source_file .
      ?source_file prov:wasDerivedFrom ?raw_file .
      ?raw_file a MS:1003083 ;
                prov:wasDerivedFrom ?sample .
      ?sample a SIO:001050 .
    }
  }) AS t;
log_enable(1);
checkpoint;