-- Catalog metadata: the responsible organisations of each repository, with
-- their parent institution as publisher, plus identifiers, descriptions,
-- citations, publication dates, conformance and licences. Sourced from the
-- repositories' "about / cite us" pages, their data policies, and the papers
-- describing each repository (December 2026).
--
--   MetaboLights            EMBL-EBI, Wellcome Genome Campus, Hinxton, UK
--   GNPS                    Center for Computational Mass Spectrometry, UC San Diego
--   MassIVE                 Center for Computational Mass Spectrometry, UC San Diego
--   Metabolomics Workbench  NMDR, San Diego Supercomputer Center, UC San Diego
--
-- Idempotent: an RDF graph is a set, so re-running adds nothing.

SPARQL INSERT DATA INTO GRAPH <https://ns.inria.fr/metaboKG/graph/main> {
  <https://ns.inria.fr/metaboKG/data/catalog/MetaboLights>
    <http://purl.org/dc/terms/creator>      "MetaboLights team, EMBL-EBI" ;
    <http://purl.org/dc/terms/publisher>    "European Molecular Biology Laboratory - European Bioinformatics Institute (EMBL-EBI)" ;
    <http://purl.org/dc/terms/identifier>   "MetaboLights" ;
    <http://purl.org/dc/terms/description>  "MetaboLights is a general-purpose, open-access repository for metabolomics studies, their raw experimental data and associated metadata, maintained by EMBL-EBI and powered by the open-source ISA framework; studies receive stable unique accession numbers such as MTBLS1." ;
    <http://purl.org/dc/terms/license>      <https://creativecommons.org/publicdomain/zero/1.0/> ;
    <http://purl.org/dc/terms/source>       <https://doi.org/10.1093/nar/gks1004> ;
    <http://purl.org/dc/terms/issued>       "2013-01-01"^^<http://www.w3.org/2001/XMLSchema#date> ;
    <http://purl.org/dc/terms/conformsTo>   <https://www.w3.org/TR/vocab-dcat-3/> .

  <https://ns.inria.fr/metaboKG/data/catalog/GNPS>
    <http://purl.org/dc/terms/creator>      "GNPS team, Center for Computational Mass Spectrometry, University of California San Diego" ;
    <http://purl.org/dc/terms/publisher>    "University of California San Diego" ;
    <http://purl.org/dc/terms/identifier>   "GNPS" ;
    <http://purl.org/dc/terms/description>  "Global Natural Products Social Molecular Networking (GNPS) is an open-access, community-curated analysis platform for sharing natural product mass spectrometry data and enabling continuous, automatic reanalysis of deposited living datasets." ;
    <http://purl.org/dc/terms/source>       <https://doi.org/10.1038/nbt.3597> ;
    <http://purl.org/dc/terms/issued>       "2016-08"^^<http://www.w3.org/2001/XMLSchema#gYearMonth> ;
    <http://purl.org/dc/terms/conformsTo>   <https://www.w3.org/TR/vocab-dcat-3/> .

  <https://ns.inria.fr/metaboKG/data/catalog/MassIVE>
    <http://purl.org/dc/terms/creator>      "Center for Computational Mass Spectrometry, University of California San Diego" ;
    <http://purl.org/dc/terms/publisher>    "University of California San Diego" ;
    <http://purl.org/dc/terms/identifier>   "MassIVE" ;
    <http://purl.org/dc/terms/description>  "MassIVE is a community resource and repository infrastructure for reproducible mass spectrometry-based proteomics, storing raw experimental data, experimental design metadata, quantitative analysis workflow scripts, intermediate files and alternative reanalyses, compatible with all mass spectrometry data acquisition types and computational analysis tools." ;
    <http://purl.org/dc/terms/source>       <https://doi.org/10.1038/s41592-020-0955-0> ;
    <http://purl.org/dc/terms/issued>       "2020-10"^^<http://www.w3.org/2001/XMLSchema#gYearMonth> ;
    <http://purl.org/dc/terms/conformsTo>   <https://www.w3.org/TR/vocab-dcat-3/> .

  <https://ns.inria.fr/metaboKG/data/catalog/MetabolomicsWorkbench>
    <http://purl.org/dc/terms/creator>      "National Metabolomics Data Repository (NMDR), San Diego Supercomputer Center, University of California San Diego" ;
    <http://purl.org/dc/terms/publisher>    "NIH Common Fund" ;
    <http://purl.org/dc/terms/identifier>   "Metabolomics Workbench" ;
    <http://purl.org/dc/terms/description>  "The Metabolomics Workbench is a public repository for metabolomics metadata and experimental data spanning species and analytical platforms, as well as metabolite standards, protocols, tutorials and analysis tools; it is part of the NIH Common Fund's Metabolomics Program." ;
    <http://purl.org/dc/terms/source>       <https://doi.org/10.1093/nar/gkv1042> ;
    <http://purl.org/dc/terms/issued>       "2016-01-04"^^<http://www.w3.org/2001/XMLSchema#date> ;
    <http://purl.org/dc/terms/conformsTo>   <https://www.w3.org/TR/vocab-dcat-3/> .
};

checkpoint;
