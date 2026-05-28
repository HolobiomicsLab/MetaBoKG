"""LinkML schema for the CSV logical sources referenced by the RML mappings.

Tables covered (one LinkML class per logical source):
    GNPS.ttl / FBMN_GNPS.ttl / MN_GPNS.ttl
        - gnps_data.csv             -> GNPSAnnotationRow
        - sources.csv               -> SourceRow
        - fbmn_cluster_summary.csv  -> FBMNClusterSummaryRow
        - fbmn_abundance.csv        -> FBMNAbundanceRow
        - cluster_info.csv          -> MNClusterInfoRow
        - cluster_summary.csv       -> MNClusterSummaryRow
    PanRedu.ttl
        - pan_redu.csv              -> PanReduRow
    MTBLS.ttl
        - mtbls_data                -> MTBLSAnnotationRow
    MW.ttl
        - mw_metabolites            -> MWMetabolitesRow
        - mw_data                   -> MWDataRow

The schema is built programmatically with ``linkml.utils.schemabuilder``.
Run this file to:

    python mapping/linkml_schema.py                # prints YAML
    python mapping/linkml_schema.py --out file.yaml
    python mapping/linkml_schema.py --shacl        # prints SHACL turtle
    python mapping/linkml_schema.py --validate path/to.csv --class GNPSAnnotationRow

Required / nullable choices were inferred from how ``mapping/script.py`` builds
each DataFrame and from the actual CSVs under ``mapping/csv_output/``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from linkml_runtime.dumpers import yaml_dumper
from linkml_runtime.linkml_model.meta import SlotDefinition
from linkml_runtime.utils.schema_builder import SchemaBuilder

SCHEMA_ID = "https://ns.inria.fr/metaboKG/schema/csv"
SCHEMA_NAME = "metaboKG_csv_sources"


# Slots used in more than one class are declared once and reused.
SHARED_SLOTS: dict[str, SlotDefinition] = {
    "task_id": SlotDefinition(
        "task_id",
        required=True,
        description="GNPS job id (parent folder name).",
    ),
    "mzml": SlotDefinition(
        "mzml",
        description="mzML filename (basename only, no directory).",
    ),
    "cluster index": SlotDefinition(
        "cluster index",
        range="integer",
        required=True,
        description="GNPS cluster index (joined with #Scan# in gnps_data).",
        minimum_value=0,
    ),
    "precursor charge": SlotDefinition(
        "precursor charge",
        range="integer",
        description="Charge state of the precursor ion.",
    ),
    "parent mass": SlotDefinition(
        "parent mass",
        range="float",
        description="Selected precursor m/z reported by GNPS.",
        minimum_value=0,
    ),
    "RTMean": SlotDefinition(
        "RTMean",
        range="float",
        description="Mean retention time across cluster members.",
        minimum_value=0,
    ),
    "software": SlotDefinition(
        "software",
        description="Name of the quantification software (e.g. MZMINE2, OPENMS).",
    ),
    "row ID": SlotDefinition(
        "row ID",
        range="integer",
        required=True,
        description="Feature row identifier from the quantification table.",
        minimum_value=0,
    ),
    "row m/z": SlotDefinition(
        "row m/z",
        range="float",
        description="Feature m/z from the quantification table.",
        minimum_value=0,
    ),
    "row retention time": SlotDefinition(
        "row retention time",
        range="float",
        description="Feature retention time from the quantification table.",
        minimum_value=0,
    ),
    "#Scan#": SlotDefinition(
        "#Scan#",
        range="integer",
        required=True,
        description="Scan id; joins with cluster index in cluster summaries.",
        minimum_value=0,
    ),
}


def build_schema() -> SchemaBuilder:
    from linkml_runtime.linkml_model.meta import ClassDefinition

    sb = SchemaBuilder(name=SCHEMA_NAME, id=SCHEMA_ID)
    sb.add_defaults()
    sb.add_prefix("metaboKG", "https://ns.inria.fr/metaboKG/schema/")
    # An open range for columns whose values vary in type across rows
    # (e.g. CAS_Number is sometimes "65-23-6" and sometimes 16287711).
    sb.add_class(ClassDefinition(name="Any", class_uri="linkml:Any"))

    _added: set[str] = set()

    def _add(slot: SlotDefinition) -> None:
        if slot.name in _added:
            return
        sb.add_slot(slot)
        _added.add(slot.name)
    sb.schema.default_prefix = "metaboKG"
    sb.schema.description = (
        "Tabular shape of the CSV logical sources consumed by the RML mappings "
        "in mapping/rml/. Produced for LinkML/SHACL validation of "
        "mapping/tmp/*.csv before materialization with morph-kgc."
    )

    for slot in SHARED_SLOTS.values():
        _add(slot)

    # ------------------------------------------------------------------
    # gnps_data.csv  (LogicalSource: <#GNPS_LogicalSource>)
    # ------------------------------------------------------------------
    # Required = present in *every* non-empty csv_output/GNPS/*/gnps_data.csv
    # AND non-null in every row (surveyed across all 325 files; empty CSVs and
    # the "", " ", "N/A" sentinels treated as null, matching script.py's
    # na_values). The first four are also structural (joins / subject keys);
    # the rest are columns GNPS populated in every surveyed job.
    gnps_required = {
        # structural keys / pipeline-guaranteed
        "#Scan#", "NumberHits", "task_id", "SpectrumID",
        # present and non-null in all surveyed jobs
        "Adduct", "Charge", "Compound_Name", "ExactMass",
        "LibMZ", "LibraryName", "LibraryQualityString", "Library_Class",
        "MQScore", "MZErrorPPM", "MassDiff", "Organism",
        "Precursor_MZ", "RT_Query", "SharedPeaks", "SpecCharge",
        "SpecMZ", "SpectrumFile", "TIC_Query", "UpdateWorkflowName",
    }
    # The lists below group GNPS columns by *type* (string / numeric / mixed);
    # optionality is driven solely by membership in `gnps_required` above, so a
    # column can appear here yet still be required. Columns absent from some
    # jobs or null in some rows (e.g. INCHI_AUX, Pubmed_ID, tags are null in
    # every row; FileScanUniqueID / InChIKey-Planar / MoleculeExplorer* are
    # absent from many jobs) stay optional. Optional columns are forced to
    # exist by _annotate_gnps_df in script.py (assigned None when missing).
    gnps_optional_str = [
        "Compound_Name", "Ion_Source", "Instrument", "Compound_Source",
        "PI", "Data_Collector", "Adduct", "IonMode", "UpdateWorkflowName",
        "LibraryQualityString", "SpectrumFile", "LibraryName", "Organism",
        "CAS_Number", "Smiles", "INCHI", "INCHI_AUX", "Library_Class",
        "InChIKey", "InChIKey-Planar", "tags",
        "internalFilename", "Chromatography",
        "FileScanUniqueID", "Pubmed_ID",
        "superclass", "class", "subclass",
        "npclassifier_superclass", "npclassifier_class", "npclassifier_pathway",
        "molecular_formula",
    ]
    gnps_optional_num = {
        "Precursor_MZ": "float",
        "ExactMass": "float",
        "Charge": "integer",
        "MQScore": "float",
        "TIC_Query": "float",
        "RT_Query": "float",
        "MZErrorPPM": "float",
        "SharedPeaks": "integer",
        "MassDiff": "float",
        "LibMZ": "float",
        "SpecMZ": "float",
        "SpecCharge": "integer",
        "NumberHits": "integer",
        "MoleculeExplorerDatasets": "integer",
        "MoleculeExplorerFiles": "integer",
    }
    # Mixed numeric / string columns — CsvLoader infers a type per row, so a
    # fixed string/number range rejects the minority form. Numeric-valued rows
    # observed across the 325 surveyed files: Compound_Name 54, Data_Collector 8,
    # INCHI_AUX 6, PI 5, tags 1 (each column is otherwise mostly the other type).
    # The Any range here overrides the string/number lists above.
    gnps_any_cols = {
        "Adduct", "CAS_Number", "Pubmed_ID", "Library_Class",
        "Compound_Name", "Data_Collector", "INCHI_AUX", "PI", "tags",
    }

    gnps_slots: list[str] = []
    all_gnps_cols = (
        gnps_required
        | set(gnps_optional_str)
        | gnps_optional_num.keys()
        | gnps_any_cols
    )
    for col in all_gnps_cols:
        if col in SHARED_SLOTS:
            gnps_slots.append(col)
            continue
        if col in gnps_any_cols:
            _add(SlotDefinition(col, range="Any", required=col in gnps_required))
        elif col in gnps_optional_num:
            _add(SlotDefinition(
                col,
                range=gnps_optional_num[col],
                required=col in gnps_required,
            ))
        else:
            _add(SlotDefinition(col, required=col in gnps_required))
        gnps_slots.append(col)

    sb.add_class(
        "GNPSAnnotationRow",
        slots=sorted(set(gnps_slots)),
        description=(
            "One row of mapping/tmp/gnps_data.csv: a candidate GNPS library "
            "match for a consensus spectrum / cluster."
        ),
    )

    # ------------------------------------------------------------------
    # sources.csv  (LogicalSource: <#Sources_LogicalSource>)
    # ------------------------------------------------------------------
    # Mandatory columns are checked at the end of build_sources_df in script.py.
    sources_slots = [
        SlotDefinition("id", range="integer", required=True,
                       description="Cluster index (FBMN/MN) or row ID (FBMN feature)."),
        SlotDefinition("collectionID", required=True,
                       description="MassIVE dataset accession (e.g. MSV000089552).",
                       pattern=r"^MSV\d+$"),
        SlotDefinition("annotation_file", required=True,
                       description="Path of the source annotation tsv."),
        SlotDefinition("NumberHits", range="integer", required=True, minimum_value=0,
                       description="Number of library hits for this scan."),
        SlotDefinition("feature_table",
                       description="Path of the FBMN quantification table; null for MN."),
        SlotDefinition("download_url", range="uri", required=True,
                       description="GNPS DownloadResult URL for this task."),
    ]
    for s in sources_slots:
        _add(s)
    sb.add_class(
        "SourceRow",
        slots=["id", "mzml", "annotation_file", "NumberHits",
               "collectionID", "task_id", "feature_table", "download_url"],
        description=(
            "One row of mapping/tmp/sources.csv, materialized by "
            "build_sources_df() in mapping/script.py."
        ),
    )

    # ------------------------------------------------------------------
    # fbmn_cluster_summary.csv  (LogicalSource: <#FBMN_Cluster_Summary_LogicalSource>)
    # ------------------------------------------------------------------
    _add(SlotDefinition("SumPeakIntensity", range="float", minimum_value=0,
                      description="Total ion current for the consensus spectrum."))
    sb.add_class(
        "FBMNClusterSummaryRow",
        slots=[
            "task_id", "cluster index", "precursor charge",
            "parent mass", "RTMean", "SumPeakIntensity", "software",
        ],
        description=(
            "One row of mapping/tmp/fbmn_cluster_summary.csv. Drives the "
            "<#FBMN_Consensus_Spectrum_Mapping> in FBMN_GNPS.ttl."
        ),
    )

    # ------------------------------------------------------------------
    # fbmn_abundance.csv  (LogicalSource: <#FBMN_Abundance_LogicalSource>)
    # ------------------------------------------------------------------
    _add(SlotDefinition("abundance", range="float", minimum_value=0,
                      description="Per-sample feature abundance (long format)."))
    sb.add_class(
        "FBMNAbundanceRow",
        slots=[
            "task_id", "row ID", "row m/z", "row retention time",
            "mzml", "abundance", "software",
        ],
        description=(
            "One row of mapping/tmp/fbmn_abundance.csv. Produced by melting "
            "the FBMN quantification table on the per-sample columns."
        ),
    )

    # ------------------------------------------------------------------
    # cluster_summary.csv  (LogicalSource: <#Cluster_Summary_LogicalSource>)
    # ------------------------------------------------------------------
    sb.add_class(
        "MNClusterSummaryRow",
        slots=["task_id", "cluster index", "precursor charge",
               "parent mass", "RTMean"],
        description=(
            "One row of mapping/tmp/cluster_summary.csv used by MN_GPNS.ttl."
        ),
    )

    # ------------------------------------------------------------------
    # cluster_info.csv  (LogicalSource: <#Cluster_Info_LogicalSource>)
    # ------------------------------------------------------------------
    mn_info_slots = [
        SlotDefinition("#ClusterIdx", range="integer", required=True,
                       description="Cluster index; joins with summary 'cluster index'."),
        SlotDefinition("#Filename", required=True,
                       description="Resolved mzML filename (original upload, mapped via params.xml)."),
        SlotDefinition("#SpecIdx", range="integer", required=True,
                       description="Index of the spectrum within the source file."),
        SlotDefinition("#ParentMass", range="float",
                       description="Precursor m/z for this MSn spectrum."),
        SlotDefinition("#Charge", range="integer",
                       description="Charge state."),
        SlotDefinition("#RetTime", range="float",
                       description="Retention time of this spectrum."),
        SlotDefinition("#PrecIntensity", range="float", minimum_value=0,
                       description="Precursor intensity (currently unused by the RML)."),
    ]
    for s in mn_info_slots:
        _add(s)
    sb.add_class(
        "MNClusterInfoRow",
        slots=["task_id", "#ClusterIdx", "#Filename", "#SpecIdx",
               "#ParentMass", "#Charge", "#RetTime", "#PrecIntensity"],
        description=(
            "One row of mapping/tmp/cluster_info.csv: a per-spectrum member "
            "of a molecular-networking cluster."
        ),
    )

    # ------------------------------------------------------------------
    # pan_redu.csv  (LogicalSource: <LS_PanRedu>)
    # ------------------------------------------------------------------
    pan_required = {"USI", "ATTRIBUTE_DatasetAccession", "filename", "mzml"}
    pan_string_cols = [
        "ATTRIBUTE_DatasetAccession", "filename", "USI", "mzml",
        "SampleType", "SampleTypeSub1", "NCBITaxonomy",
        "SampleCollectionMethod", "SampleExtractionMethod",
        "InternalStandardsUsed", "MassSpectrometer",
        "IonizationSourceAndPolarity", "ChromatographyAndPhase",
        "SubjectIdentifierAsRecorded", "BiologicalSex", "UBERONBodyPartName",
        "TermsofPosition", "HealthStatus", "DOIDCommonName",
        "ComorbidityListDOIDIndex", "SampleCollectionDateandTime",
        "Country", "HumanPopulationDensity", "LatitudeandLongitude",
        "DepthorAltitudeMeters", "qiita_sample_name", "UniqueSubjectID",
        "LifeStage", "UBERONOntologyIndex", "DOIDOntologyIndex",
        "NCBIRank", "NCBIDivision", "ENVOEnvironmentBiome",
        "ENVOEnvironmentMaterial", "ENVOBroadScale", "ENVOLocalScale",
        "ENVOMediumScale", "ENVOEnvironmentBiomeIndex",
        "ENVOEnvironmentMaterialIndex", "ENVOLocalScaleIndex",
        "ENVOBroadScaleIndex", "ENVOMediumScaleIndex", "DataSource",
        "NCBISuperkingdom", "NCBIKingdom", "NCBIPhylum", "NCBIClass",
        "NCBIOrder", "NCBIFamily", "NCBIGenus", "NCBISpecies",
        "classification", "Polarity", "IonizationSource", "iri_source",
    ]
    pan_numeric_cols = {
        "AgeInYears": "float",
        "MS2spectra_count": "integer",
        "YearOfAnalysis": "integer",
    }
    pan_slots = []
    for col in pan_string_cols:
        _add(SlotDefinition(col, required=col in pan_required))
        pan_slots.append(col)
    for col, rng in pan_numeric_cols.items():
        _add(SlotDefinition(col, range=rng))
        pan_slots.append(col)

    sb.add_class(
        "PanReduRow",
        slots=sorted(pan_slots),
        description=(
            "One row of mapping/tmp/pan_redu.csv. Restricted (by script.py) "
            "to rows whose ATTRIBUTE_DatasetAccession starts with 'MSV'."
        ),
        slot_usage={
            "ATTRIBUTE_DatasetAccession": SlotDefinition(
                name="ATTRIBUTE_DatasetAccession",
                pattern=r"^MSV\d+$",
                required=True,
            ),
        },
    )

    # ------------------------------------------------------------------
    # mtbls_data  (LogicalSource: <#MTBLS_LogicalSource>)
    # ------------------------------------------------------------------
    # MetaboLights MAF rows (m_*_maf.tsv via maf_to_dfs). The subject key is
    # <MTBLS_Unique_Key> = "{SML_ID}", so SML_ID is the only structural
    # required column; annotation_file is required because it seeds the
    # <#MTBLS_AnnotationFile_URI>. Everything else is a per-row attribute that
    # simply yields no triple when absent.
    mtbls_attr_slots = [
        SlotDefinition("database_identifier",
              description="Cross-reference id from the source database."),
        SlotDefinition("chemical_formula", description="Molecular formula."),
        SlotDefinition("smiles", description="SMILES string."),
        SlotDefinition("inchi", description="InChI string."),
        SlotDefinition("metabolite_identification", description="Reported metabolite name."),
        SlotDefinition("fragmentation", description="Fragmentation description."),
        SlotDefinition("modifications", description="Adduct ion form / modification."),
        SlotDefinition("species", description="Source organism name."),
        SlotDefinition("database", description="Source database name."),
        SlotDefinition("database_version", description="Source database version."),
        SlotDefinition("search_engine", description="Identification search engine."),
        SlotDefinition("uri", description="See-also URI for the metabolite."),
        SlotDefinition("charge", range="integer", description="Charge state (may be negative)."),
        SlotDefinition("reliability", range="integer", minimum_value=0,
              description="MetaboLights identification reliability (0-4)."),
        SlotDefinition("taxid", range="integer", minimum_value=0,
              description="NCBI taxonomy id of the species."),
        SlotDefinition("mass_to_charge", range="float", minimum_value=0,
              description="Experimental m/z."),
        SlotDefinition("retention_time", range="float", minimum_value=0,
              description="Retention time."),
        SlotDefinition("search_engine_score", range="float",
              description="Identification score."),
        SlotDefinition("smallmolecule_abundance_sub", range="float", minimum_value=0,
              description="Mean small-molecule abundance."),
        SlotDefinition("smallmolecule_abundance_stdev_sub", range="float", minimum_value=0,
              description="Abundance standard deviation."),
        SlotDefinition("smallmolecule_abundance_std_error_sub", range="float", minimum_value=0,
              description="Abundance standard error."),
    ]
    _add(SlotDefinition("SML_ID", required=True,
               description="MetaboLights small molecule id; subject key (<MTBLS_Unique_Key>)."))
    mtbls_slots = ["SML_ID", "annotation_file"]
    for s in mtbls_attr_slots:
        _add(s)
        mtbls_slots.append(s.name)
    sb.add_class(
        "MTBLSAnnotationRow",
        slots=sorted(set(mtbls_slots)),
        description=(
            "One row of the mtbls_data DataFrame (MetaboLights MAF via "
            "maf_to_dfs): a metabolite assignment. Drives the TriplesMaps in "
            "MTBLS.ttl."
        ),
    )

    # ------------------------------------------------------------------
    # mw_metabolites + mw_data  (LogicalSources in MW.ttl)
    # ------------------------------------------------------------------
    # mwTab rows (via mw_to_dfs). <MW_Unique_Key> = "{study_id}_{analysis_id}_
    # {Metabolite}", so those three are structural keys shared by both
    # DataFrames; mw_data additionally keys on `sample`. The float `abundance`
    # slot is shared with FBMNAbundanceRow.
    _add(SlotDefinition("study_id", required=True,
               description="Metabolomics Workbench study accession (e.g. ST000123)."))
    _add(SlotDefinition("analysis_id", required=True,
               description="Metabolomics Workbench analysis accession (e.g. AN000123)."))
    _add(SlotDefinition("Metabolite", required=True,
               description="Metabolite name; part of <MW_Unique_Key>."))
    _add(SlotDefinition("sample", required=True,
               description="Sample identifier (mw_data column header before melt)."))

    mw_meta_attr_slots = [
        SlotDefinition("pubchem_id", description="PubChem CID."),
        SlotDefinition("inchi_key", description="InChIKey."),
        SlotDefinition("kegg_id", description="KEGG compound id."),
        SlotDefinition("other_id", description="Additional cross-reference id."),
        SlotDefinition("other_id_type", description="Database of `other_id`."),
        SlotDefinition("ion_mode", description="Ionization mode."),
        SlotDefinition("instrument", description="Instrument name."),
        SlotDefinition("ri_type", description="Retention index type."),
        SlotDefinition("moverz_quant", range="float", minimum_value=0,
              description="Quantitation m/z."),
        SlotDefinition("ri", range="float", minimum_value=0,
              description="Retention index."),
    ]
    mw_meta_slots = ["study_id", "analysis_id", "Metabolite", "annotation_file"]
    for s in mw_meta_attr_slots:
        _add(s)
        mw_meta_slots.append(s.name)
    sb.add_class(
        "MWMetabolitesRow",
        slots=sorted(set(mw_meta_slots)),
        description=(
            "One row of the mw_metabolites DataFrame (mwTab via mw_to_dfs): a "
            "metabolite identification in a MW analysis."
        ),
    )

    sb.add_class(
        "MWDataRow",
        slots=["study_id", "analysis_id", "Metabolite", "sample", "abundance"],
        description=(
            "One row of the mw_data DataFrame: a per-sample abundance for a "
            "MW metabolite (long format after melt)."
        ),
    )

    return sb


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------

def _emit_yaml(out: Path | None) -> None:
    sb = build_schema()
    text = yaml_dumper.dumps(sb.schema)
    if out is None:
        sys.stdout.write(text)
    else:
        out.write_text(text)


def _emit_shacl(out: Path | None) -> None:
    from linkml.generators.shaclgen import ShaclGenerator

    sb = build_schema()
    text = ShaclGenerator(sb.schema).serialize()
    if out is None:
        sys.stdout.write(text)
    else:
        out.write_text(text)


def _safe_key(name: str) -> str:
    """Mirror the JSON-Schema property name produced by LinkML for a slot."""
    return name.replace(" ", "_").replace("-", "_")


def _validate(csv_path: Path, class_name: str) -> int:
    from linkml.validator import Validator
    from linkml.validator.loaders import CsvLoader
    from linkml.validator.plugins import JsonschemaValidationPlugin
    from linkml.validator.loaders.loader import Loader

    sb = build_schema()
    validator = Validator(
        schema=sb.schema,
        validation_plugins=[JsonschemaValidationPlugin(closed=False)],
    )

    class _KeyNormalizingLoader(Loader):
        """Wrap a Loader and rename keys so they match LinkML's JSON-Schema form."""

        def __init__(self, inner: Loader) -> None:
            super().__init__(inner.source)
            self._inner = inner

        def iter_instances(self):
            for inst in self._inner.iter_instances():
                yield {_safe_key(k): v for k, v in inst.items()}

    inner = CsvLoader(
        str(csv_path),
        target_class=class_name,
        skip_empty_rows=True,
    )
    n_bad = 0
    report = validator.validate_source(
        _KeyNormalizingLoader(inner), target_class=class_name
    )
    for problem in report.results:
        n_bad += 1
        sys.stderr.write(f"{problem.message}\n")
    print(f"{csv_path}: {n_bad} problems against {class_name}")
    return 1 if n_bad else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Write to file instead of stdout.")
    parser.add_argument("--shacl", action="store_true",
                        help="Emit SHACL turtle instead of LinkML YAML.")
    parser.add_argument("--validate", type=Path,
                        help="Validate a CSV file against --class.")
    parser.add_argument("--class", dest="cls",
                        help="LinkML class to validate the CSV against.")
    args = parser.parse_args()

    if args.validate is not None:
        if not args.cls:
            parser.error("--validate requires --class")
        return _validate(args.validate, args.cls)

    if args.shacl:
        _emit_shacl(args.out)
    else:
        _emit_yaml(args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
