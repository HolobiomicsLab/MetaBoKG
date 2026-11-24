-- MetaBoKG annotation -> sample links, run by
-- mapping/load_to_virtuoso.py once the bulk load is done (they read the loaded
-- graph). The inserts are idempotent (INSERT SOFT), so the file can be rerun
-- on its own with --links-only.
--
-- Per-query OWL inference over the schema and ontology graphs is set up by
-- the same script (rdfs_rule_set 'owl'); queries opt in with
--     define input:inference "owl"

-- GNPS annotation -> sample.
--
-- A GNPS annotation derives from a GNPS spectrum: the consensus spectrum of an
-- FBMN feature (MS:1003067, FBMN_GNPS.ttl) directly, or the clustered MSn
-- spectrum of a molecular networking job (MS:1000580, MN_GPNS.ttl) through its
-- spectrum cluster. Both are keyed on the task USI, so they are the GNPS
-- spectra of spectrum_match.ttl, matched there (SIO:000482) to MASSIVE
-- spectra, members of raw files whose IRI is the one PanRedu.ttl derives from
-- their sample. The chain
--   annotation -> [spectrum cluster ->] GNPS spectrum -> MASSIVE spectrum
--     <- raw file -> sample
-- is shortcut into annotation prov:wasDerivedFrom sample, as for MW / MTBLS
-- below. Only raw files Pan-ReDU ties to a sample lead to one.
--
-- log_enable(2, 1): row-by-row autocommit with transaction logging off. Each
-- inserted triple commits on its own, so no single transaction outgrows
-- TransactionAfterImageLimit ([Parameters], ~50 MB by default), and nothing is
-- written to virtuoso.trx; the checkpoint below makes the result durable.
-- (The limit itself can be raised with VIRT_Parameters_TransactionAfterImageLimit
-- in docker-compose.virtuoso.yml, for updates sent through the SPARQL endpoint.)
log_enable(2, 1);
-- The inserts go through SQL (INSERT SOFT into DB.DBA.RDF_QUAD over a SPARQL
-- derived table) rather than SPARQL INSERT: a SPARQL INSERT ... WHERE collects
-- its triples in a hash dictionary capped at 2,097,150 entries ("D1CTX: Hash
-- dictionary is full"), which these links exceed. valmode "LONG" returns the
-- IRI_IDs themselves; SOFT skips quads already present. No DISTINCT: SOFT
-- already drops the duplicate pairs (one per matched MASSIVE spectrum of the
-- same file), and a DISTINCT would hash every pair in memory before the first
-- insert, up to the per-query memory cap; without it the rows stream.
INSERT SOFT DB.DBA.RDF_QUAD (G, S, P, O)
SELECT iri_to_id ('https://ns.inria.fr/metaboKG/graph/main'), t.annotation,
       iri_to_id ('http://www.w3.org/ns/prov#wasDerivedFrom'), t.sample
FROM (SPARQL
  define output:valmode "LONG"
  PREFIX prov: <http://www.w3.org/ns/prov#>
  PREFIX SIO: <http://semanticscience.org/resource/SIO_>
  PREFIX MS: <http://purl.obolibrary.org/obo/MS_>
  PREFIX MBS: <https://ns.inria.fr/metaboKG/schema/>
  SELECT ?annotation ?sample
  WHERE {
    GRAPH <https://ns.inria.fr/metaboKG/graph/main> {
      VALUES ?spectrum_type { MS:1000580 MS:1003067 }
      ?gnps_spectrum a ?spectrum_type ;
                     SIO:000482 ?massive_spectrum .
      ?raw_file prov:hadMember ?massive_spectrum ;
                prov:wasDerivedFrom ?sample .
      ?sample a SIO:001050 .
      # FBMN: from the consensus spectrum; MN: from its spectrum cluster
      { ?annotation prov:wasDerivedFrom ?gnps_spectrum }
      UNION
      { ?annotation prov:wasDerivedFrom ?cluster .
        ?cluster prov:wasDerivedFrom ?gnps_spectrum }
      ?annotation a MBS:MolecularAnnotation .
    }
  }) AS t;

-- Metabolomics Workbench / MetaboLights annotation -> sample.
--
-- MW.ttl and MTBLS.ttl already give the chain
--   molecular annotation -> raw file -> sample,
-- whose last hop comes from PanRedu.ttl: the raw file IRI is keyed on the same
-- Pan-ReDU USI on both sides. An annotation derives only from the raw files of
-- the samples its metabolite has a non-empty, non-zero abundance in (the MAF /
-- mwTab matrix melted by mapping/script.py), so it is linked to the samples it
-- was measured in, not to every sample of the analysis. The abundance values
-- themselves are only mapped with mapping.script --abundance.
-- Only raw files (dcat:Distribution, MS:1003083) derive from a sample, which
-- keeps GNPS out: there the annotation derives from a consensus spectrum or a
-- spectrum cluster, linked to the sample by the insert above.
INSERT SOFT DB.DBA.RDF_QUAD (G, S, P, O)
SELECT iri_to_id ('https://ns.inria.fr/metaboKG/graph/main'), t.annotation,
       iri_to_id ('http://www.w3.org/ns/prov#wasDerivedFrom'), t.sample
FROM (SPARQL
  define output:valmode "LONG"
  PREFIX prov: <http://www.w3.org/ns/prov#>
  PREFIX SIO: <http://semanticscience.org/resource/SIO_>
  PREFIX MS: <http://purl.obolibrary.org/obo/MS_>
  PREFIX MBS: <https://ns.inria.fr/metaboKG/schema/>
  PREFIX dcat: <http://www.w3.org/ns/dcat#>
  SELECT ?annotation ?sample
  WHERE {
    GRAPH <https://ns.inria.fr/metaboKG/graph/main> {
      ?annotation a MBS:MolecularAnnotation ;
                  prov:wasDerivedFrom ?raw_file .
      ?raw_file a dcat:Distribution ;
                prov:wasDerivedFrom ?sample .
      ?sample a SIO:001050 .
    }
  }) AS t;
log_enable(1);
checkpoint;