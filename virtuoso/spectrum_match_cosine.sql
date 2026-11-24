-- Cosine similarity of each GNPS -> MASSIVE spectrum match (RDF 1.2).
--
-- spectrum_match.ttl asserts, for each row of spectrum_matches.csv,
--     <gnps spectrum> SIO:000482 <massive spectrum>    (and the reverse)
-- This script annotates the GNPS -> MASSIVE triple with the row's cosine,
-- through a reifier typed as the score, as the MQScore nodes of GNPS.ttl are:
--     <match> rdf:reifies <<( <gnps spectrum> SIO:000482 <massive spectrum> )>> ;
--             a MS:1003304 ;                     # spectral dot product (cosine)
--             prov:value "0.9982"^^xsd:double .
-- i.e. in Turtle 1.2:  <gnps> SIO:000482 <massive> ~ <match> {| prov:value 0.9982 |} .
-- The reifier IRI is .../spectrum-match/<md5(gnps_usi massive_usi_scan)>.
--
-- Query it with
--     SELECT ?gnps ?massive ?cos WHERE {
--       ?m rdf:reifies <<( ?gnps SIO:000482 ?massive )>> ; prov:value ?cos }
--
-- Needs spectrum_matches.csv in the container: docker-compose.virtuoso.yml
-- mounts mapping/csv_output on /csv (and lists /csv in DirsAllowed). Run it
-- after the bulk load:
--     docker exec -i metabokg-virtuoso isql 1111 dba dba < virtuoso/spectrum_match_cosine.sql
-- Progress goes to virtuoso.log every million rows. INSERT SOFT makes a rerun
-- skip what is already there.
--
-- How it works. Virtuoso stores a triple term as an IRI
--     urn:rdf-star:triple:<S iri_id>:<P iri_id>:i<O iri_id>
-- (checked on 7.2.18: what SPARQL INSERT writes for <<( s p o )>>, which
-- isTRIPLE/SUBJECT/OBJECT and <<( )>> patterns then read back), so the quads
-- can be written straight into DB.DBA.RDF_QUAD. The CSV (17 GB, 56.7 M rows)
-- is streamed with csv_parse, one callback per row, so there is no staging
-- table. Spectrum IRIs are rebuilt as morph-kgc mints them from the
-- msn-spectrum/{usi} template: Python quote(usi, safe=''). sprintf('%U') gives
-- the same except for '@' and '`', which it leaves as is (the USIs hold
-- neither, but they are encoded anyway). A row whose spectra are not in the
-- graph is skipped, so the script never adds a triple term about spectra the
-- mapping did not produce.

CREATE PROCEDURE DB.DBA.MBK_SPECTRUM_IRI (in usi varchar) returns varchar
{
  return concat ('https://ns.inria.fr/metaboKG/data/msn-spectrum/',
    replace (replace (sprintf ('%U', usi), '@', '%40'), '`', '%60'));
}
;

-- Callback: r = (gnps_usi, cosine, massive_usi_scan, massive_mzml_usi, pmid,
-- task_id, massive_id); cbd = vector (graph IID, rdf:reifies, rdf:type,
-- prov:value, MS:1003304, SIO:000482 IIDs, row counter, skipped counter).
CREATE PROCEDURE DB.DBA.MBK_COSINE_ROW (inout r any, in inx int, inout cbd any)
{
  declare g_iid, s_iid, o_iid, m_iid, tt_iid any;
  cbd[6] := cbd[6] + 1;
  if (mod (cbd[6], 1000000) = 0)
    log_message (sprintf ('spectrum_match_cosine: %d rows, %d skipped', cbd[6], cbd[7]));
  s_iid := iri_to_id (DB.DBA.MBK_SPECTRUM_IRI (r[0]), 0);
  o_iid := iri_to_id (DB.DBA.MBK_SPECTRUM_IRI (r[2]), 0);
  if (s_iid is null or o_iid is null)
    {
      cbd[7] := cbd[7] + 1;
      return;
    }
  g_iid := cbd[0];
  m_iid := iri_to_id (concat ('https://ns.inria.fr/metaboKG/data/spectrum-match/',
    md5 (concat (r[0], ' ', r[2]))));
  tt_iid := iri_to_id (sprintf ('urn:rdf-star:triple:%d:%d:i%d',
    iri_id_num (s_iid), iri_id_num (cbd[5]), iri_id_num (o_iid)));
  INSERT SOFT DB.DBA.RDF_QUAD (G, S, P, O) VALUES (g_iid, m_iid, cbd[1], tt_iid);
  INSERT SOFT DB.DBA.RDF_QUAD (G, S, P, O) VALUES (g_iid, m_iid, cbd[2], cbd[4]);
  INSERT SOFT DB.DBA.RDF_QUAD (G, S, P, O)
    VALUES (g_iid, m_iid, cbd[3], cast (r[1] as double precision));
}
;

CREATE PROCEDURE DB.DBA.MBK_LOAD_COSINE (in csv_path varchar, in graph varchar)
{
  declare ses, cbd any;
  -- row-by-row autocommit, no transaction log (see link_samples.sql)
  log_enable (2, 1);
  cbd := vector (
    iri_to_id (graph),
    iri_to_id ('http://www.w3.org/1999/02/22-rdf-syntax-ns#reifies'),
    iri_to_id ('http://www.w3.org/1999/02/22-rdf-syntax-ns#type'),
    iri_to_id ('http://www.w3.org/ns/prov#value'),
    iri_to_id ('http://purl.obolibrary.org/obo/MS_1003304'),
    iri_to_id ('http://semanticscience.org/resource/SIO_000482'),
    0, 0);
  ses := file_open (csv_path);
  csv_parse (ses, 'DB.DBA.MBK_COSINE_ROW', cbd, 1, null);   -- 1: skip header
  log_message (sprintf ('spectrum_match_cosine: done, %d rows, %d skipped', cbd[6], cbd[7]));
  return sprintf ('%d rows, %d skipped (spectra not in the graph)', cbd[6], cbd[7]);
}
;

SELECT DB.DBA.MBK_LOAD_COSINE ('/csv/spectrum_matches.csv', 'https://ns.inria.fr/metaboKG/graph/main');
checkpoint;
