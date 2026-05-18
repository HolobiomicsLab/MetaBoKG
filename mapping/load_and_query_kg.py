"""Run the MetaBoKG competency questions against a SPARQL endpoint, save CSVs.

Default endpoint is the Virtuoso instance from docker-compose.virtuoso.yml at
http://localhost:8890/sparql (override with --endpoint or SPARQL_ENDPOINT).
Loading is done by mapping/load_to_virtuoso.py — this script only queries.

Results land under CQ/{id}.csv.
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from pathlib import Path

import requests

CQ_OUTPUT_DIR = Path("CQ")
DEFAULT_ENDPOINT = "http://localhost:8890/sparql"


SPARQL_PREFIXES = """
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
PREFIX MS: <http://purl.obolibrary.org/obo/MS_>
PREFIX SIO: <http://semanticscience.org/resource/SIO_>
PREFIX oboInOwl: <http://www.geneontology.org/formats/oboInOwl#>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX MSIO: <http://purl.obolibrary.org/obo/MSIO_>
PREFIX AFO: <http://purl.allotrope.org/ontologies/role#AFRL_>
PREFIX NCIT: <http://purl.obolibrary.org/obo/NCIT_>
PREFIX OBI: <http://purl.obolibrary.org/obo/OBI_>
PREFIX MBprop: <https://ns.inria.fr/metaboKG/schema/property/>
PREFIX MBclass: <https://ns.inria.fr/metaboKG/schema/class/>
PREFIX CHMO: <http://purl.obolibrary.org/obo/CHMO_>
PREFIX GENEPIO: <http://purl.obolibrary.org/obo/GENEPIO_>
PREFIX EFO: <http://www.ebi.ac.uk/efo/EFO_>
PREFIX CHEBI: <http://purl.obolibrary.org/obo/CHEBI_>
PREFIX NCBITaxon: <http://purl.obolibrary.org/obo/NCBITaxon_>
PREFIX NCBITaxRank: <http://purl.obolibrary.org/obo/TAXRANK_>
PREFIX ENVO: <http://purl.obolibrary.org/obo/ENVO_>
PREFIX CID: <https://pubchem.ncbi.nlm.nih.gov/rest/rdf/compound/CID>
PREFIX NPC: <https://w3id.org/emi/npc#>
PREFIX OWL: <http://www.w3.org/2002/07/owl#>
PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX dct: <http://purl.org/dc/terms/>
PREFIX MBD: <https://ns.inria.fr/metaboKG/data/>
PREFIX MBS: <https://ns.inria.fr/metaboKG/schema/>
"""


COMPETENCY_QUERIES: dict[str, str] = {
    # ------------------------------------------------------------------
    # CQ1 - Bridge integrity: GNPS annotations on PanRedu samples
    # ------------------------------------------------------------------
    "CQ1": """
SELECT ?title (COUNT(DISTINCT ?ann) AS ?nAnn) (COUNT(DISTINCT ?samp) AS ?nSamp)
       (SAMPLE(?taxon) AS ?taxonExample)
WHERE {
  ?ann  a MBclass:MolecularAnnotation ; SIO:000675 ?uA . ?uA MBprop:collectionID ?coll .
  ?samp a SIO:001050 ;                  SIO:000675 ?uS . ?uS MBprop:collectionID ?coll .
  ?coll dct:title ?title .
  OPTIONAL {
    ?samp prov:wasDerivedFrom ?src . ?src a ?taxon .
    FILTER STRSTARTS(STR(?taxon), "http://purl.obolibrary.org/obo/NCBITaxon_")
  }
}
GROUP BY ?title
ORDER BY DESC(?nAnn)
""",
    # ------------------------------------------------------------------
    # CQ2 - Coverage matrix: collections x pipelines
    # ------------------------------------------------------------------
    "CQ2": """
SELECT ?title ?pipeline (COUNT(DISTINCT ?ann) AS ?nAnn)
WHERE {
  ?ann a MBclass:MolecularAnnotation ;
       SIO:000675 ?u ; prov:wasGeneratedBy ?tool .
  ?tool a ?pipeline .
  FILTER(?pipeline IN (MBclass:GNPS, MBclass:FBMN, MBclass:MolecularNetworking))
  ?u MBprop:collectionID ?coll . ?coll dct:title ?title .
}
GROUP BY ?title ?pipeline
ORDER BY ?title
""",
    # ------------------------------------------------------------------
    # CQ3 - Compound recurrence across studies
    # ------------------------------------------------------------------
    "CQ3": """
SELECT ?ik (COUNT(DISTINCT ?title) AS ?nStudies)
       (GROUP_CONCAT(DISTINCT ?title; separator=",") AS ?studies)
WHERE {
  ?ann a MBclass:MolecularAnnotation ; SIO:000675 ?u ; SIO:000008 ?lib .
  ?lib a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?u MBprop:collectionID ?coll . ?coll dct:title ?title .
}
GROUP BY ?ik
ORDER BY DESC(?nStudies)
""",
    # ------------------------------------------------------------------
    # CQ4 - Studies sharing a chemical signature
    # ------------------------------------------------------------------
    "CQ4": """
SELECT ?titleA ?titleB (COUNT(DISTINCT ?ik) AS ?shared)
WHERE {
  ?annA a MBclass:MolecularAnnotation ; SIO:000675 ?uA ; SIO:000008 ?lib .
  ?annB a MBclass:MolecularAnnotation ; SIO:000675 ?uB ; SIO:000008 ?lib .
  ?lib a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?uA MBprop:collectionID ?cA . ?cA dct:title ?titleA .
  ?uB MBprop:collectionID ?cB . ?cB dct:title ?titleB .
  FILTER (STR(?titleA) < STR(?titleB))
}
GROUP BY ?titleA ?titleB
ORDER BY DESC(?shared)
LIMIT 50
""",
    # ------------------------------------------------------------------
    # CQ5 - Method-conditioned re-annotation
    # ------------------------------------------------------------------
    # Polarity and ion-source are both stored as `?ms SIO:000008 ?x`;
    # they are distinguished by value (polarity = MS:1000076/MS:1000077,
    # ion source = MS:1000073/MS:1000389).
    "CQ5": """
SELECT ?polarity ?ionSource ?ik (COUNT(DISTINCT ?title) AS ?nStudies)
WHERE {
  ?ann a MBclass:MolecularAnnotation ; SIO:000675 ?uA ; SIO:000008 ?lib .
  ?lib a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?uA MBprop:collectionID ?coll . ?coll dct:title ?title .

  ?prot a SIO:001043 ; SIO:000675 ?uS ; SIO:000008 ?ms .
  ?uS  MBprop:collectionID ?coll .
  ?ms  a MS:1000463 ; SIO:000008 ?polarity ; SIO:000008 ?ionSource .
  FILTER(?polarity   IN (MS:1000076, MS:1000077))
  FILTER(?ionSource  IN (MS:1000073, MS:1000389))
}
GROUP BY ?polarity ?ionSource ?ik
HAVING (COUNT(DISTINCT ?title) > 2)
ORDER BY DESC(?nStudies)
LIMIT 500
""",
    # ------------------------------------------------------------------
    # CQ6 - Organism x compound across studies
    # ------------------------------------------------------------------
    # HAVING + LIMIT to keep the cross product tractable on the live
    # endpoint (>40k taxa x >11k compounds before filtering).
    "CQ6": """
SELECT ?taxon ?ik (COUNT(DISTINCT ?title) AS ?nStudies)
WHERE {
  ?ann  a MBclass:MolecularAnnotation ; SIO:000675 ?uA ; SIO:000008 ?lib .
  ?lib  a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn  a MS:1002894 ; prov:value ?ik .
  ?uA   MBprop:collectionID ?coll . ?coll dct:title ?title .

  ?samp a SIO:001050 ; SIO:000675 ?uS ; prov:wasDerivedFrom ?src .
  ?uS   MBprop:collectionID ?coll .
  ?src  a ?taxon .
  FILTER STRSTARTS(STR(?taxon), "http://purl.obolibrary.org/obo/NCBITaxon_")
}
GROUP BY ?taxon ?ik
HAVING (COUNT(DISTINCT ?title) > 5)
ORDER BY DESC(?nStudies)
LIMIT 500
""",
    # ------------------------------------------------------------------
    # CQ7 - Extraction method <-> chemical class
    # ------------------------------------------------------------------
    # PanRedu mints extraction-method URIs under
    # https://ns.inria.fr/metaboKG/schema/class/ (e.g. methanol__100__,
    # ethanol_water__1_1_, methyltertbutylether_methanol_water__2_1_1_),
    # without a stable "extraction/" prefix. We pick them out by matching
    # the actual solvent/extraction vocabulary observed in the data.
    "CQ7": """
SELECT ?extractionMethod ?cfClassLabel (COUNT(DISTINCT ?ann) AS ?nAnn)
WHERE {
  ?prot a SIO:001043 ; SIO:000675 ?uS ; SIO:000008 ?extractionMethod .
  ?uS MBprop:collectionID ?coll .
  FILTER STRSTARTS(STR(?extractionMethod),
                   "https://ns.inria.fr/metaboKG/schema/class/")
  FILTER(REGEX(STR(?extractionMethod),
               "(methanol|ethanol|water|isopropanol|acetonitrile|chloroform|dichloromethane|ethyl_acetate|methyltertbutyl|solid_phase|swabs|in_vivo)"))

  ?ann a MBclass:MolecularAnnotation ; SIO:000675 ?uA ; SIO:000008 ?cca .
  ?uA MBprop:collectionID ?coll .
  ?cca SIO:000223 MBclass:CF_Class ; prov:value ?cfClassLabel .
}
GROUP BY ?extractionMethod ?cfClassLabel
ORDER BY DESC(?nAnn)
LIMIT 500
""",
    # ------------------------------------------------------------------
    # CQ8 - Internal-standard footprint across studies
    # ------------------------------------------------------------------
    # Internal standards are minted under
    # https://ns.inria.fr/metaboKG/schema/class/internal_standard_*
    # (not data/internal_standard).
    "CQ8": """
SELECT ?internalStd (COUNT(DISTINCT ?title) AS ?nStudies)
WHERE {
  ?prot a SIO:001043 ; SIO:000675 ?uS ; SIO:000008 ?internalStd .
  ?uS MBprop:collectionID ?coll . ?coll dct:title ?title .
  FILTER STRSTARTS(STR(?internalStd),
                   "https://ns.inria.fr/metaboKG/schema/class/internal_standard")
}
GROUP BY ?internalStd
ORDER BY DESC(?nStudies)
""",
    # ------------------------------------------------------------------
    # CQ9 - UAI completeness across mappings
    # ------------------------------------------------------------------
    "CQ9": """
SELECT (COUNT(*) AS ?nUAI)
       (SUM(IF(BOUND(?c), 1, 0)) AS ?nColl)
       (SUM(IF(BOUND(?m), 1, 0)) AS ?nMzml)
       (SUM(IF(BOUND(?a), 1, 0)) AS ?nAnn)
       (SUM(IF(BOUND(?h), 1, 0)) AS ?nHit)
       (SUM(IF(BOUND(?ft), 1, 0)) AS ?nFeatTable)
       (SUM(IF(BOUND(?f), 1, 0)) AS ?nFeat)
       (SUM(IF(BOUND(?s), 1, 0)) AS ?nScan)
WHERE {
  ?u a MBclass:UAI .
  OPTIONAL { ?u MBprop:collectionID ?c }
  OPTIONAL { ?u MBprop:mzml         ?m }
  OPTIONAL { ?u MBprop:annotation   ?a }
  OPTIONAL { ?u MBprop:hit          ?h }
  OPTIONAL { ?u MBprop:featureTable ?ft }
  OPTIONAL { ?u MBprop:feature      ?f }
  OPTIONAL { ?u MBprop:scan         ?s }
}
""",
    # ------------------------------------------------------------------
    # CQ10 - Missing-metadata audit per collection
    # ------------------------------------------------------------------
    # The previous version asked for polarity != ionSource on a node
    # that carries both via SIO:000008, which produces a Cartesian
    # product and times out. We split the OPTIONALs and use explicit
    # value-set filters (polarity = MS:1000076/MS:1000077,
    # ion source = MS:1000073/MS:1000389).
    "CQ10": """
SELECT ?title
       (COUNT(DISTINCT ?samp) AS ?nSamples)
       (SUM(IF(BOUND(?taxon), 0, 1)) AS ?missingOrganism)
       (SUM(IF(BOUND(?pol),   0, 1)) AS ?missingPolarity)
       (SUM(IF(BOUND(?ion),   0, 1)) AS ?missingIonSource)
WHERE {
  ?samp a SIO:001050 ; SIO:000675 ?uS .
  ?uS MBprop:collectionID ?coll . ?coll dct:title ?title .
  OPTIONAL { ?samp prov:wasDerivedFrom ?src . ?src a ?taxon .
             FILTER STRSTARTS(STR(?taxon), "http://purl.obolibrary.org/obo/NCBITaxon_") }
  OPTIONAL {
    ?prot a SIO:001043 ; SIO:000675 ?uP ; SIO:000008 ?ms .
    ?uP MBprop:collectionID ?coll .
    ?ms a MS:1000463 ; SIO:000008 ?pol .
    FILTER(?pol IN (MS:1000076, MS:1000077))
  }
  OPTIONAL {
    ?prot2 a SIO:001043 ; SIO:000675 ?uP2 ; SIO:000008 ?ms2 .
    ?uP2 MBprop:collectionID ?coll .
    ?ms2 a MS:1000463 ; SIO:000008 ?ion .
    FILTER(?ion IN (MS:1000073, MS:1000389))
  }
}
GROUP BY ?title
ORDER BY DESC(?missingOrganism)
""",
    # ------------------------------------------------------------------
    # CQ11 - Year-of-analysis vs annotation coverage
    # ------------------------------------------------------------------
    "CQ11": """
SELECT ?year (COUNT(DISTINCT ?samp) AS ?nSamples)
             (COUNT(DISTINCT ?ann)  AS ?nAnn)
             ((xsd:decimal(COUNT(DISTINCT ?ann)) / COUNT(DISTINCT ?samp)) AS ?annPerSample)
WHERE {
  ?samp a SIO:001050 ; SIO:000675 ?uS ; SIO:000008 ?year .
  FILTER (DATATYPE(?year) = xsd:gYear)
  ?uS MBprop:collectionID ?coll .
  OPTIONAL {
    ?ann a MBclass:MolecularAnnotation ; SIO:000675 ?uA .
    ?uA MBprop:collectionID ?coll .
  }
}
GROUP BY ?year
ORDER BY ?year
""",
    # ------------------------------------------------------------------
    # CQ12 - RT drift of the same compound across instruments
    # ------------------------------------------------------------------
    "CQ12": """
SELECT ?ik ?ms
       (AVG(xsd:decimal(?rt)) AS ?avgRT)
       (ABS(AVG(xsd:decimal(?rt) * xsd:decimal(?rt))
            - AVG(xsd:decimal(?rt)) * AVG(xsd:decimal(?rt))) AS ?varRT)
       (COUNT(?rt) AS ?n)
WHERE {
  ?ann a MBclass:MolecularAnnotation ;
       SIO:000675 ?uA ; SIO:000008 ?lib ; prov:wasDerivedFrom ?c .
  ?lib a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?c SIO:000011 ?rtNode . ?rtNode a MBclass:MeanRT ; prov:value ?rt .

  ?uA MBprop:collectionID ?coll .
  ?prot a SIO:001043 ; SIO:000675 ?uS ; SIO:000008 ?ms .
  ?uS MBprop:collectionID ?coll .
  ?ms a MS:1000463 .
}
GROUP BY ?ik ?ms
HAVING (COUNT(?rt) > 3)
ORDER BY DESC(?varRT)
""",
    # ------------------------------------------------------------------
    # CQ13 - RT consistency across studies on the same chromatography
    # ------------------------------------------------------------------
    # ChromatographyAndPhase is mapped to CHMO ontology terms
    # (e.g. CHMO:0002302 "liquid chromatography"), not to a custom
    # data/chromato namespace. Filter on the CHMO_ prefix and cap the
    # join cost with HAVING + LIMIT.
    "CQ13": """
SELECT ?chrom ?ik
       (AVG(xsd:decimal(?rt)) AS ?avgRT)
       (COUNT(DISTINCT ?title) AS ?nStudies)
WHERE {
  ?ann a MBclass:MolecularAnnotation ;
       SIO:000675 ?uA ; SIO:000008 ?lib ; prov:wasDerivedFrom ?c .
  ?lib a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?c SIO:000011 ?rtNode . ?rtNode a MBclass:MeanRT ; prov:value ?rt .

  ?uA MBprop:collectionID ?coll . ?coll dct:title ?title .
  ?prot a SIO:001043 ; SIO:000675 ?uS ; SIO:000008 ?chrom .
  ?uS MBprop:collectionID ?coll .
  FILTER STRSTARTS(STR(?chrom), "http://purl.obolibrary.org/obo/CHMO_")
}
GROUP BY ?chrom ?ik
HAVING (COUNT(DISTINCT ?title) > 1)
ORDER BY DESC(?nStudies)
LIMIT 500
""",
    # ------------------------------------------------------------------
    # CQ14 - Cluster mean RT vs member-spectrum RTs
    # ------------------------------------------------------------------
    # Virtuoso rejects ORDER BY DESC(ABS(<aggregate expr>)); wrap the
    # aggregation in a sub-select and sort on a plain spread proxy.
    "CQ14": """
SELECT ?cluster ?clusterRT ?memberAvgRT ?memberMinRT ?memberMaxRT
       (?memberMaxRT - ?memberMinRT AS ?rtSpread)
WHERE {
  {
    SELECT ?cluster
           (AVG(xsd:decimal(?rtMean))   AS ?clusterRT)
           (AVG(xsd:decimal(?rtMember)) AS ?memberAvgRT)
           (MIN(xsd:decimal(?rtMember)) AS ?memberMinRT)
           (MAX(xsd:decimal(?rtMember)) AS ?memberMaxRT)
    WHERE {
      ?cluster a MS:1003265 ; SIO:000011 ?meanNode ; prov:wasDerivedFrom ?msn .
      ?meanNode a MBclass:MeanRT ; prov:value ?rtMean .
      ?msn a MS:1000580 ; SIO:000011 ?rtNode .
      ?rtNode a MS:1000894 ; prov:value ?rtMember .
    }
    GROUP BY ?cluster
    HAVING (COUNT(?msn) > 2)
  }
}
ORDER BY DESC(?rtSpread)
LIMIT 500
""",
    # ------------------------------------------------------------------
    # CQ15 - Co-eluting annotated compounds within a study
    # ------------------------------------------------------------------
    # Pinned to a single collection (MSV000084794) to keep the
    # cartesian join cost bounded; replace the title literal to run
    # the analysis on a different study.
    "CQ15": """
SELECT ?ikA ?ikB ?rtA ?rtB
WHERE {
  {
    SELECT ?ik (AVG(xsd:decimal(?rt)) AS ?rtAvg)
    WHERE {
      ?ann a MBclass:MolecularAnnotation ;
           SIO:000675 ?u ; SIO:000008 ?lib ; prov:wasDerivedFrom ?c .
      ?lib a MS:1003172 ; SIO:000008 ?ikn . ?ikn a MS:1002894 ; prov:value ?ik .
      ?c SIO:000011 ?rtNode . ?rtNode a MBclass:MeanRT ; prov:value ?rt .
      ?u MBprop:collectionID ?coll . ?coll dct:title "MSV000084794" .
    } GROUP BY ?ik
  }
  BIND(?ik AS ?ikA) BIND(?rtAvg AS ?rtA)
  {
    SELECT (?ik AS ?ikB) (AVG(xsd:decimal(?rt)) AS ?rtB)
    WHERE {
      ?ann a MBclass:MolecularAnnotation ;
           SIO:000675 ?u ; SIO:000008 ?lib ; prov:wasDerivedFrom ?c .
      ?lib a MS:1003172 ; SIO:000008 ?ikn . ?ikn a MS:1002894 ; prov:value ?ik .
      ?c SIO:000011 ?rtNode . ?rtNode a MBclass:MeanRT ; prov:value ?rt .
      ?u MBprop:collectionID ?coll . ?coll dct:title "MSV000084794" .
    } GROUP BY ?ik
  }
  FILTER (STR(?ikA) < STR(?ikB) && ABS(?rtA - ?rtB) < 5)
}
ORDER BY (?rtA + ?rtB)
LIMIT 500
""",
    # ------------------------------------------------------------------
    # CQ16 - Elution order vs hydrophobicity proxy
    # ------------------------------------------------------------------
    "CQ16": """
SELECT ?title ?ik ?smiles (AVG(xsd:decimal(?rt)) AS ?avgRT)
WHERE {
  ?ann a MBclass:MolecularAnnotation ;
       SIO:000675 ?u ; SIO:000008 ?lib ; prov:wasDerivedFrom ?c .
  ?lib a MS:1003172 ; SIO:000008 ?ikn, ?sm .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?sm  a MS:1000868 ; prov:value ?smiles .
  ?c SIO:000011 ?rtNode . ?rtNode a MBclass:MeanRT ; prov:value ?rt .
  ?u MBprop:collectionID ?coll . ?coll dct:title ?title .
  FILTER(?title = "MSV000084794")
}
GROUP BY ?title ?ik ?smiles
ORDER BY ?avgRT
""",
    # ------------------------------------------------------------------
    # CQ17 - Precursor m/z reproducibility per compound
    # ------------------------------------------------------------------
    "CQ17": """
SELECT ?ik
       (AVG(xsd:decimal(?mz)) AS ?avgMz)
       (ABS(AVG(xsd:decimal(?mz)*xsd:decimal(?mz))
            - AVG(xsd:decimal(?mz))*AVG(xsd:decimal(?mz))) AS ?varMz)
       (COUNT(?mz) AS ?n)
WHERE {
  ?ann a MBclass:MolecularAnnotation ; SIO:000008 ?lib ; prov:wasDerivedFrom ?c .
  ?lib a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?c SIO:000008 ?pmz . ?pmz a MS:1002234 ; prov:value ?mz .
}
GROUP BY ?ik
HAVING (COUNT(?mz) > 5)
ORDER BY DESC(?varMz)
""",
    # ------------------------------------------------------------------
    # CQ18 - Observed vs library precursor m/z (cross-check MZErrorPPM)
    # ------------------------------------------------------------------
    "CQ18": """
SELECT ?ann ?obsMz ?libMz ?ppmStored
       ((xsd:decimal(?obsMz) - xsd:decimal(?libMz))
        * 1000000.0 / xsd:decimal(?libMz) AS ?ppmComputed)
WHERE {
  ?ann a MBclass:MolecularAnnotation ;
       SIO:000008 ?lib ;
       prov:wasDerivedFrom ?c ;
       prov:hasPrimarySource ?ir .

  ?lib a MS:1003172 ; SIO:000008 ?lpmz .
  ?lpmz a MS:1002234 ; prov:value ?libMz .

  ?c SIO:000008 ?opmz .
  ?opmz a MS:1002234 ; prov:value ?obsMz .

  ?ir a MS:1001405 ; prov:had_member ?ppmNode .
  ?ppmNode a MS:4000072 ; prov:value ?ppmStored .

  FILTER(xsd:decimal(?libMz) > 0)
}
ORDER BY DESC(ABS(?ppmComputed - xsd:decimal(?ppmStored)))
LIMIT 50
""",
    # ------------------------------------------------------------------
    # CQ19 - Adduct distribution per compound
    # ------------------------------------------------------------------
    "CQ19": """
SELECT ?ik ?adduct (COUNT(DISTINCT ?ann) AS ?nAnn)
       (COUNT(DISTINCT ?title) AS ?nStudies)
WHERE {
  ?ann a MBclass:MolecularAnnotation ; SIO:000675 ?u ; SIO:000008 ?lib .
  ?lib a MS:1003172 ; SIO:000008 ?ikn, ?add .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?add a MS:1002813 ; prov:value ?adduct .
  ?u MBprop:collectionID ?coll . ?coll dct:title ?title .
}
GROUP BY ?ik ?adduct
ORDER BY ?ik DESC(?nStudies)
""",
    # ------------------------------------------------------------------
    # CQ20 - Polarity-adduct consistency
    # ------------------------------------------------------------------
    # PanRedu writes polarity using MS:1000076 (negative scan) and
    # MS:1000077 (positive scan), not the legacy MS:1000129/MS:1000130
    # codes referenced in earlier drafts.
    "CQ20": """
SELECT ?adduct ?polarity (COUNT(DISTINCT ?ann) AS ?nAnn)
WHERE {
  ?ann a MBclass:MolecularAnnotation ; SIO:000675 ?uA ; SIO:000008 ?lib .
  ?lib a MS:1003172 ; SIO:000008 ?add .
  ?add a MS:1002813 ; prov:value ?adduct .
  ?uA MBprop:collectionID ?coll .

  ?prot a SIO:001043 ; SIO:000675 ?uS ; SIO:000008 ?ms .
  ?uS MBprop:collectionID ?coll .
  ?ms a MS:1000463 ; SIO:000008 ?polarity .
  FILTER(?polarity IN (MS:1000076, MS:1000077))
}
GROUP BY ?adduct ?polarity
ORDER BY ?adduct
""",
    # ------------------------------------------------------------------
    # CQ21 - Mass-accuracy audit end-to-end
    # ------------------------------------------------------------------
    "CQ21": """
SELECT ?ann ?ik ?adduct ?neutralMass ?obsMz ?shift
       ((xsd:decimal(?obsMz) - (xsd:decimal(?neutralMass) + ?shift))
        * 1000000.0 / xsd:decimal(?neutralMass) AS ?ppm)
WHERE {
  VALUES (?adduct ?shift) {
    ("M+H"   1.00728)  ("M-H"   -1.00728)
    ("M+Na"  22.98922) ("M+K"   38.96316)
    ("M+NH4" 18.03383)
  }
  ?ann a MBclass:MolecularAnnotation ; SIO:000008 ?lib ; prov:wasDerivedFrom ?c .
  ?lib a MS:1003172 ;
       SIO:000008 ?ikn, ?nm, ?add .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?nm  a MS:1001117 ; prov:value ?neutralMass .
  ?add a MS:1002813 ; prov:value ?adduct .

  ?c SIO:000008 ?opmz .
  ?opmz a MS:1002234 ; prov:value ?obsMz .

  FILTER(xsd:decimal(?neutralMass) > 0)
}
ORDER BY DESC(ABS(?ppm))
LIMIT 100
""",
    # ------------------------------------------------------------------
    # CQ22 - Charge-state coverage per compound
    # ------------------------------------------------------------------
    "CQ22": """
SELECT ?ik ?charge (COUNT(DISTINCT ?ann) AS ?nAnn)
WHERE {
  ?ann a MBclass:MolecularAnnotation ; SIO:000008 ?lib ; prov:wasDerivedFrom ?c .
  ?lib a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?c SIO:000008 ?ch . ?ch a MS:1000041 ; prov:value ?charge .
}
GROUP BY ?ik ?charge
ORDER BY ?ik ?charge
""",
    # ------------------------------------------------------------------
    # CQ23 - Score-confidence stratification
    # ------------------------------------------------------------------
    "CQ23": """
SELECT ?title
       (AVG(xsd:decimal(?mq))  AS ?avgMQ)
       (AVG(xsd:decimal(?sp))  AS ?avgSharedPeaks)
       (COUNT(?ann) AS ?n)
WHERE {
  ?ann a MBclass:MolecularAnnotation ;
       SIO:000675 ?u ; prov:hasPrimarySource ?ir .
  ?ir a MS:1001405 ;
      prov:had_member ?mqNode , ?spNode .
  ?mqNode a MBclass:MQScore ; prov:value ?mq .
  ?spNode a MS:1003306    ; prov:value ?sp .
  ?u MBprop:collectionID ?coll . ?coll dct:title ?title .
}
GROUP BY ?title
ORDER BY DESC(?avgMQ)
""",
    # ------------------------------------------------------------------
    # CQ24 - Library quality (gold/silver/bronze) vs MQScore
    # ------------------------------------------------------------------
    "CQ24": """
SELECT ?qualityLabel
       (AVG(xsd:decimal(?mq)) AS ?avgMQ)
       (COUNT(?ann)            AS ?n)
WHERE {
  ?ann a MBclass:MolecularAnnotation ;
       SIO:000008 ?lib ; prov:hasPrimarySource ?ir .
  ?lib a MS:1003172 ; SIO:000008 ?q .
  ?q a MBclass:LibrarySpecrumQuality .
  OPTIONAL { ?q rdfs:label ?qualityLabel }
  ?ir a MS:1001405 ; prov:had_member ?mqNode .
  ?mqNode a MBclass:MQScore ; prov:value ?mq .
}
GROUP BY ?qualityLabel
ORDER BY DESC(?avgMQ)
""",
    # ------------------------------------------------------------------
    # CQ25 - Compound x library coverage
    # ------------------------------------------------------------------
    "CQ25": """
SELECT ?ik (COUNT(DISTINCT ?lib) AS ?nLibraries)
WHERE {
  ?lib a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn a MS:1002894 ; prov:value ?ik .
}
GROUP BY ?ik
ORDER BY DESC(?nLibraries)
""",
    # ------------------------------------------------------------------
    # CQ26 - Mass-difference outliers
    # ------------------------------------------------------------------
    "CQ26": """
SELECT ?title ?ann ?massDiff
WHERE {
  ?ann a MBclass:MolecularAnnotation ;
       SIO:000675 ?u ; prov:hasPrimarySource ?ir .
  ?ir a MS:1001405 ; prov:had_member ?mdNode .
  ?mdNode a MS:1001976 ; prov:value ?massDiff .
  FILTER(xsd:decimal(?massDiff) > 0.5)
  ?u MBprop:collectionID ?coll . ?coll dct:title ?title .
}
ORDER BY DESC(xsd:decimal(?massDiff))
LIMIT 100
""",
    # ------------------------------------------------------------------
    # CQ27 - Classyfire x NPC co-classification
    # ------------------------------------------------------------------
    "CQ27": """
SELECT ?cfClassLabel ?npcPathwayLabel (COUNT(DISTINCT ?ann) AS ?n)
WHERE {
  ?ann a MBclass:MolecularAnnotation ;
       SIO:000008 ?cca , ?ncn .
  ?cca SIO:000223 MBclass:CF_Class ; prov:value ?cfClassLabel .
  ?ncn SIO:000223 NPC:Pathway       ; prov:value ?npcPathwayLabel .
}
GROUP BY ?cfClassLabel ?npcPathwayLabel
ORDER BY DESC(?n)
""",
    # ------------------------------------------------------------------
    # CQ28 - Multi-level chemical-taxonomy completeness
    # ------------------------------------------------------------------
    "CQ28": """
SELECT (COUNT(*) AS ?nAnn)
       (SUM(IF(BOUND(?cfs ), 1, 0)) AS ?cfSuper)
       (SUM(IF(BOUND(?cfc ), 1, 0)) AS ?cfClass)
       (SUM(IF(BOUND(?cfsb), 1, 0)) AS ?cfSub)
       (SUM(IF(BOUND(?nps ), 1, 0)) AS ?npcSuper)
       (SUM(IF(BOUND(?npc ), 1, 0)) AS ?npcClass)
       (SUM(IF(BOUND(?npp ), 1, 0)) AS ?npcPathway)
WHERE {
  ?ann a MBclass:MolecularAnnotation .
  OPTIONAL { ?ann SIO:000008 ?cfs  . ?cfs  SIO:000223 MBclass:CF_Superclass }
  OPTIONAL { ?ann SIO:000008 ?cfc  . ?cfc  SIO:000223 MBclass:CF_Class }
  OPTIONAL { ?ann SIO:000008 ?cfsb . ?cfsb SIO:000223 MBclass:CF_Subclass }
  OPTIONAL { ?ann SIO:000008 ?nps  . ?nps  SIO:000223 NPC:Superclass }
  OPTIONAL { ?ann SIO:000008 ?npc  . ?npc  SIO:000223 NPC:Class }
  OPTIONAL { ?ann SIO:000008 ?npp  . ?npp  SIO:000223 NPC:Pathway }
}
""",
    # ------------------------------------------------------------------
    # CQ29 - Domain compliance of UAI properties
    # ------------------------------------------------------------------
    "CQ29": """
SELECT ?p (COUNT(*) AS ?nOffenders)
WHERE {
  VALUES ?p {
    MBprop:collectionID MBprop:hit MBprop:annotation MBprop:mzml
    MBprop:featureTable MBprop:feature MBprop:scan
  }
  ?s ?p ?o .
  FILTER NOT EXISTS { ?s a MBclass:UAI }
}
GROUP BY ?p
""",
    # ------------------------------------------------------------------
    # CQ30 - Orphan annotations
    # ------------------------------------------------------------------
    "CQ30": """
SELECT (COUNT(*) AS ?nOrphans)
WHERE {
  ?ann a MBclass:MolecularAnnotation .
  OPTIONAL { ?ann SIO:000675 ?u . ?u MBprop:collectionID ?coll .
             OPTIONAL { ?samp a SIO:001050 ; SIO:000675 ?uS . ?uS MBprop:collectionID ?coll } }
  FILTER ( !BOUND(?u) || !BOUND(?samp) )
}
""",
    # ------------------------------------------------------------------
    # CQ31a - Cluster typing drift (annotation counts per cluster type)
    # ------------------------------------------------------------------
    "CQ31a": """
SELECT ?clusterType (COUNT(DISTINCT ?ann) AS ?nAnn) (COUNT(DISTINCT ?c) AS ?nClusters)
WHERE {
  ?ann a MBclass:MolecularAnnotation ; prov:wasDerivedFrom ?c .
  ?c a ?clusterType .
  FILTER(?clusterType IN (MS:1003265, MS:1003067))
}
GROUP BY ?clusterType
""",
    # ------------------------------------------------------------------
    # CQ31b - Subjects typed under both cluster classes
    # ------------------------------------------------------------------
    "CQ31b": """
SELECT (COUNT(*) AS ?nDouble) WHERE {
  ?c a MS:1003265 , MS:1003067 .
}
""",
    # ==================================================================
    # 7. Reverse-metabolomics-style queries
    #
    # Inspired by:
    #   - Gentry et al., Nature 626, 419-426 (2024) — "Reverse metabolomics
    #     for the discovery of chemical structures from humans", esp.
    #     Fig. 2b/c (biofluid x compound heatmap), Fig. 2a/E.D. Fig. 2a
    #     (phylogenetic kingdom x compound) and Fig. 2d (compound x
    #     health phenotype).
    #   - Charron-Lamoureux et al., Nat. Protoc. 20, 2960-2993 (2025) —
    #     "A guide to reverse metabolomics", which formalises the workflow
    #     of (compound, ReDU metadata) summaries: organ/biofluid, sample
    #     type, organism and phenotype.
    # ==================================================================

    # ------------------------------------------------------------------
    # CQ32 - Compound -> sample subtype (biofluid/tissue/...) footprint
    # ------------------------------------------------------------------
    # Reverse-metabolomics analogue of Gentry et al. Fig. 2b/c: for each
    # InChIKey, count where in the body / sample subtype it has been
    # annotated. Sample subtypes are ReDU's biofluid/tissue equivalents,
    # ingested as MBclass:sampletype_sub_*.
    "CQ32": """
SELECT ?sampleSubType ?ik
       (COUNT(DISTINCT ?samp)  AS ?nSamples)
       (COUNT(DISTINCT ?title) AS ?nStudies)
WHERE {
  ?ann a MBclass:MolecularAnnotation ; SIO:000675 ?uA ; SIO:000008 ?lib .
  ?lib a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?uA  MBprop:collectionID ?coll . ?coll dct:title ?title .

  ?samp a SIO:001050 ; SIO:000675 ?uS ; SIO:000008 ?sampleSubType .
  ?uS   MBprop:collectionID ?coll .
  FILTER STRSTARTS(STR(?sampleSubType),
                   "https://ns.inria.fr/metaboKG/schema/class/sampletype_sub_")
}
GROUP BY ?sampleSubType ?ik
HAVING (COUNT(DISTINCT ?title) > 3)
ORDER BY DESC(?nSamples)
LIMIT 500
""",
    # ------------------------------------------------------------------
    # CQ33 - Compound -> top-level sample type (animal/bacteria/plant/...)
    # ------------------------------------------------------------------
    # Reverse-metabolomics analogue of Gentry et al. Ext. Data Fig. 2a:
    # per InChIKey, where does it show up across the major ReDU sample
    # kingdoms (animal, plant, bacteria, fungi, food, environmental,
    # culture_*, blank_*).
    "CQ33": """
SELECT ?sampleType ?ik
       (COUNT(DISTINCT ?samp)  AS ?nSamples)
       (COUNT(DISTINCT ?title) AS ?nStudies)
WHERE {
  ?ann a MBclass:MolecularAnnotation ; SIO:000675 ?uA ; SIO:000008 ?lib .
  ?lib a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?uA  MBprop:collectionID ?coll . ?coll dct:title ?title .

  ?samp a SIO:001050 ; SIO:000675 ?uS ; SIO:000008 ?sampleType .
  ?uS   MBprop:collectionID ?coll .
  FILTER STRSTARTS(STR(?sampleType),
                   "https://ns.inria.fr/metaboKG/schema/class/sampletype_")
  FILTER (!STRSTARTS(STR(?sampleType),
                     "https://ns.inria.fr/metaboKG/schema/class/sampletype_sub_"))
}
GROUP BY ?sampleType ?ik
HAVING (COUNT(DISTINCT ?title) > 3)
ORDER BY DESC(?nSamples)
LIMIT 500
""",
    # ------------------------------------------------------------------
    # CQ34 - Compound x health-status association
    # ------------------------------------------------------------------
    # Reverse-metabolomics analogue of Gentry et al. Fig. 2d (frequency
    # of bile-acid amidates across health phenotypes). PanRedu encodes
    # the host health state on the `?src` node via
    # MBclass:ChronicIllness / MBclass:AcuteIllness, and NCIT_C89346
    # (no disease reported) / NCIT_C39298 (medical history).
    "CQ34": """
SELECT ?healthStatus ?ik (COUNT(DISTINCT ?samp) AS ?nSamples)
WHERE {
  ?ann a MBclass:MolecularAnnotation ; SIO:000675 ?uA ; SIO:000008 ?lib .
  ?lib a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?uA  MBprop:collectionID ?coll .

  ?samp a SIO:001050 ; SIO:000675 ?uS ; prov:wasDerivedFrom ?src .
  ?uS   MBprop:collectionID ?coll .
  ?src  SIO:000008 ?healthStatus .
  VALUES ?healthStatus {
    MBclass:ChronicIllness
    MBclass:AcuteIllness
    <http://purl.obolibrary.org/obo/NCIT_C89346>
    <http://purl.obolibrary.org/obo/NCIT_C39298>
  }
}
GROUP BY ?healthStatus ?ik
HAVING (COUNT(DISTINCT ?samp) > 10)
ORDER BY DESC(?nSamples)
LIMIT 500
""",
    # ------------------------------------------------------------------
    # CQ35 - Microbial-producer screen
    # ------------------------------------------------------------------
    # Reverse-metabolomics analogue of Gentry et al. Fig. 4 and the
    # microbeMASST step in the Charron-Lamoureux et al. protocol: per
    # InChIKey, list NCBITaxon entries observed on bacterial-culture
    # samples (`sampletype_culture_bacterial`) - the kind of evidence
    # used to nominate microbial producers of bile-amidate metabolites.
    "CQ35": """
SELECT ?ik ?taxon (COUNT(DISTINCT ?samp) AS ?nCultures)
WHERE {
  ?ann a MBclass:MolecularAnnotation ; SIO:000675 ?uA ; SIO:000008 ?lib .
  ?lib a MS:1003172 ; SIO:000008 ?ikn .
  ?ikn a MS:1002894 ; prov:value ?ik .
  ?uA  MBprop:collectionID ?coll .

  ?samp a SIO:001050 ; SIO:000675 ?uS ;
        SIO:000008 MBclass:sampletype_culture_bacterial ;
        prov:wasDerivedFrom ?src .
  ?uS   MBprop:collectionID ?coll .
  ?src  a ?taxon .
  FILTER STRSTARTS(STR(?taxon),
                   "http://purl.obolibrary.org/obo/NCBITaxon_")
}
GROUP BY ?ik ?taxon
HAVING (COUNT(DISTINCT ?samp) > 1)
ORDER BY DESC(?nCultures)
LIMIT 500
""",
}


# ---------------------------------------------------------------------------
# SPARQL helpers
# ---------------------------------------------------------------------------

def run_query(endpoint: str, sparql: str) -> dict:
    r = requests.post(
        endpoint,
        data={"query": sparql},
        headers={"Accept": "application/sparql-results+json"},
        timeout=600,
    )
    r.raise_for_status()
    return r.json()


# ---------------------------------------------------------------------------
# Pretty-print SPARQL JSON results as a small text table
# ---------------------------------------------------------------------------

def save_results_csv(name: str, result: dict, out_dir: Path) -> Path:
    """Write the JSON SPARQL results as a CSV file under out_dir/{name}.csv."""
    out_dir.mkdir(parents=True, exist_ok=True)
    head = result.get("head", {}).get("vars", [])
    rows = result.get("results", {}).get("bindings", [])
    out_path = out_dir / f"{name}.csv"
    with out_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(head)
        for r in rows:
            writer.writerow([r.get(v, {}).get("value", "") for v in head])
    return out_path


def print_results(name: str, result: dict, max_rows: int = 5) -> None:
    head = result.get("head", {}).get("vars", [])
    rows = result.get("results", {}).get("bindings", [])

    print(f"\n--- {name} ({len(rows)} row(s)) ---")
    if not rows:
        print("  (no results)")
        return

    def cell(binding: dict, var: str) -> str:
        b = binding.get(var)
        if b is None:
            return ""
        return str(b.get("value", ""))

    widths = {v: max(len(v), *(len(cell(r, v)) for r in rows[:max_rows])) for v in head}
    sep = "  "
    print(sep.join(v.ljust(widths[v]) for v in head))
    print(sep.join("-" * widths[v] for v in head))
    for r in rows[:max_rows]:
        print(sep.join(cell(r, v).ljust(widths[v]) for v in head))
    if len(rows) > max_rows:
        print(f"  ... ({len(rows) - max_rows} more rows truncated)")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--endpoint",
        default=os.environ.get("SPARQL_ENDPOINT", DEFAULT_ENDPOINT),
        help=f"SPARQL endpoint URL (default: {DEFAULT_ENDPOINT}, env: SPARQL_ENDPOINT)",
    )
    parser.add_argument(
        "--only",
        nargs="*",
        metavar="ID",
        help="Run only these CQ ids (e.g. --only CQ1 CQ3 CQ27).",
    )
    args = parser.parse_args()

    endpoint = args.endpoint
    print(f"[info] SPARQL endpoint: {endpoint}")

    queries = COMPETENCY_QUERIES
    if args.only:
        wanted = set(args.only)
        queries = {k: v for k, v in queries.items() if k in wanted}
        missing = wanted - set(queries)
        if missing:
            print(f"[warn] Unknown CQ ids ignored: {sorted(missing)}", file=sys.stderr)

    print(f"\n[info] Running {len(queries)} competency queries (output dir: {CQ_OUTPUT_DIR}) ...")
    CQ_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, sparql in queries.items():
        if (CQ_OUTPUT_DIR / f"{name}.csv").exists():
            print(f"\n[{name}] SKIPPED (output file already exists)")
            continue
        try:
            t0 = time.time()
            res = run_query(endpoint, SPARQL_PREFIXES + "\n" + sparql)
            dt = time.time() - t0
            out_path = save_results_csv(name, res, CQ_OUTPUT_DIR)
            n_rows = len(res.get("results", {}).get("bindings", []))
            print(f"\n[{name}] executed in {dt:.2f}s -> {out_path} ({n_rows} rows)")
            print_results(name, res)
        except Exception as e:  # noqa: BLE001
            print(f"\n[{name}] FAILED: {e}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
