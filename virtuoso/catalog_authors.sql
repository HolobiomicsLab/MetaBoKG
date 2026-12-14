-- Catalog authors: the responsible organisations of each repository, with
-- their parent institution as publisher. Sourced from the repositories'
-- "about / cite us" pages (December 2026).
--
--   MetaboLights            EMBL-EBI, Wellcome Genome Campus, Hinxton, UK
--   GNPS                    Center for Computational Mass Spectrometry, UC San Diego
--   MassIVE                 Center for Computational Mass Spectrometry, UC San Diego
--   Metabolomics Workbench  NMDR, San Diego Supercomputer Center, UC San Diego
--
-- Idempotent: an RDF graph is a set, so re-running adds nothing.

SPARQL INSERT DATA INTO GRAPH <https://ns.inria.fr/metaboKG/graph/main> {
  <https://ns.inria.fr/metaboKG/data/catalog/MetaboLights>
    <http://purl.org/dc/terms/creator>   "MetaboLights team, EMBL-EBI" ;
    <http://purl.org/dc/terms/publisher> "European Molecular Biology Laboratory - European Bioinformatics Institute (EMBL-EBI)" .

  <https://ns.inria.fr/metaboKG/data/catalog/GNPS>
    <http://purl.org/dc/terms/creator>   "GNPS team, Center for Computational Mass Spectrometry, University of California San Diego" ;
    <http://purl.org/dc/terms/publisher> "University of California San Diego" .

  <https://ns.inria.fr/metaboKG/data/catalog/MassIVE>
    <http://purl.org/dc/terms/creator>   "Center for Computational Mass Spectrometry, University of California San Diego" ;
    <http://purl.org/dc/terms/publisher> "University of California San Diego" .

  <https://ns.inria.fr/metaboKG/data/catalog/MetabolomicsWorkbench>
    <http://purl.org/dc/terms/creator>   "National Metabolomics Data Repository (NMDR), San Diego Supercomputer Center, University of California San Diego" ;
    <http://purl.org/dc/terms/publisher> "NIH Common Fund" .
};

checkpoint;
