import json
from mzml2isa.usermeta import UserMetaLoader
import pandas as pd


def build_usermeta(row: pd.Series) -> dict:
    """Build a usermeta dict from a single ReDU metadata row.

    Maps ReDU/GNPS metadata fields to the mzml2isa UserMetaLoader dict structure,
    which mirrors the usermeta.xlsx template sections:
      - Assay Parameters
      - Characteristics
      - Protocol Description
      - Investigation
      - Study
    """

    def clean(val):
        """Return None if value is missing or not meaningful."""
        if val is None:
            return None
        s = str(val).strip()
        if s.lower() in ("missing value", "not specified", "not applicable", "n/a", ""):
            return None
        return s

    # ── Extract and parse raw fields ──────────────────────────────────────────

    # NCBITaxonomy: "1883|Streptomyces" → accession + name
    ncbi_tax = clean(row.get("NCBITaxonomy", ""))
    organism_accession, organism_name = None, None
    if ncbi_tax and "|" in ncbi_tax:
        organism_accession, organism_name = ncbi_tax.split("|", 1)

    # MassSpectrometer: "Q Exactive|MS:1001911" → name + accession
    ms_raw = clean(row.get("MassSpectrometer", ""))
    ms_name, ms_accession = ms_raw, None
    if ms_raw and "|" in ms_raw:
        ms_name, ms_accession = ms_raw.split("|", 1)

    ionization = clean(
        row.get("IonizationSourceAndPolarity", "")
    )  # e.g. "electrospray ionization (positive)"
    chroma = clean(row.get("ChromatographyAndPhase", ""))  # e.g. "reverse phase (C18)"
    uberon_part = clean(row.get("UBERONBodyPartName", ""))
    ncbi_species = clean(row.get("NCBISpecies", ""))
    sample_type = clean(row.get("SampleType", ""))
    ext_method = clean(row.get("SampleExtractionMethod", ""))
    int_std = clean(row.get("InternalStandardsUsed", ""))
    country = clean(row.get("Country", ""))
    year = clean(row.get("YearOfAnalysis", ""))
    collection_date = clean(row.get("SampleCollectionDateandTime", ""))
    release_date = collection_date or year
    dataset_id = clean(row.get("ATTRIBUTE_DatasetAccession", "")) or clean(
        row.get("DatasetAccession", "")
    )

    # ── Build protocol description strings ────────────────────────────────────

    chroma_desc = "; ".join(filter(None, [chroma, ionization])) or None

    ms_desc = "; ".join(filter(None, [ms_name, ms_accession])) or None

    sc_desc = (
        "; ".join(
            filter(
                None,
                [
                    clean(row.get("SampleCollectionMethod", "")),
                    f"Country: {country}" if country else None,
                    f"Collection date: {collection_date}" if collection_date else None,
                ],
            )
        )
        or None
    )

    ext_desc = (
        "; ".join(
            filter(
                None,
                [
                    ext_method,
                    f"Internal standard: {int_std}" if int_std else None,
                ],
            )
        )
        or None
    )

    taxonomy_desc = (
        "; ".join(
            filter(
                None,
                [
                    f"NCBIPhylum: {clean(row.get('NCBIPhylum', ''))}"
                    if clean(row.get("NCBIPhylum", ""))
                    else None,
                    f"NCBIClass: {clean(row.get('NCBIClass', ''))}"
                    if clean(row.get("NCBIClass", ""))
                    else None,
                    f"NCBIOrder: {clean(row.get('NCBIOrder', ''))}"
                    if clean(row.get("NCBIOrder", ""))
                    else None,
                    f"NCBIFamily: {clean(row.get('NCBIFamily', ''))}"
                    if clean(row.get("NCBIFamily", ""))
                    else None,
                    f"NCBIGenus: {clean(row.get('NCBIGenus', ''))}"
                    if clean(row.get("NCBIGenus", ""))
                    else None,
                ],
            )
        )
        or None
    )

    # ── Assemble each section of the usermeta dict ────────────────────────────

    # Assay Parameters (top-level keys, each with a "value" sub-key)
    assay_params = {
        **({"Column type": {"value": chroma}} if chroma else {}),
        **({"Post Extraction": {"value": int_std}} if int_std else {}),
        **({"Derivatization": {"value": ionization}} if ionization else {}),
    }

    # Characteristics
    organism = {
        **({"name": organism_name} if organism_name else {}),
        **({"accession": organism_accession} if organism_accession else {}),
        **({"ref": "NCBI"} if (organism_name or organism_accession) else {}),
    }
    characteristics = {
        **({"organism": organism} if organism else {}),
        **({"organism_part": {"name": uberon_part}} if uberon_part else {}),
        **(
            {"organism_variant": {"name": ncbi_species, "ref": "NCBI"}}
            if ncbi_species
            else {}
        ),
    }

    # Protocol Descriptions
    description = {
        **({"chroma": chroma_desc} if chroma_desc else {}),
        **({"extraction": ext_desc} if ext_desc else {}),
        **({"mass_spec": ms_desc} if ms_desc else {}),
        **({"sample_collect": sc_desc} if sc_desc else {}),
    }

    # Investigation
    investigation = {
        **({"identifier": dataset_id} if dataset_id else {}),
        **({"release_date": release_date} if release_date else {}),
    }

    # Study
    study = {
        **({"identifier": dataset_id} if dataset_id else {}),
        **({"release_date": release_date} if release_date else {}),
        **({"title": f"Sample type: {sample_type}"} if sample_type else {}),
        **({"description": taxonomy_desc} if taxonomy_desc else {}),
    }

    # ── Final assembly ────────────────────────────────────────────────────────
    return {
        **assay_params,
        **({"characteristics": characteristics} if characteristics else {}),
        **({"description": description} if description else {}),
        **({"investigation": investigation} if investigation else {}),
        **({"study": study} if study else {}),
    }
