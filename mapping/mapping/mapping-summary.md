# Mapping Summary: ISA-Tab, mzTab-M 2.0, mzTab 1.0, MAF

Sources:
- ISA-Tab Scientific Data configuration specification (ISA-Tab PDF)
- mzTab-M 2.0 (Metabolomics) specification PDF
- mzTab 1.0 specification PDF
- MAF (Metabolite Annotation File) - LC-MS results

## ISA-Tab (core spec)

ISA-Tab uses **Investigation**, **Study**, and **Assay** files. Study/Assay files are tabular with column headers in the first row. Column headers are nodes and attributes (with qualifiers).

### Investigation file (all labels)

| Section | Label (column/field) | Description (summary) | Multiple values per column |
|---|---|---|---|
| ONTOLOGY SOURCE REFERENCE | Term Source Name | Ontology/CV name. | No (repeat columns allowed) |
| ONTOLOGY SOURCE REFERENCE | Term Source File | Ontology/CV file or URI. | No (repeat columns allowed) |
| ONTOLOGY SOURCE REFERENCE | Term Source Version | Ontology/CV version. | No (repeat columns allowed) |
| ONTOLOGY SOURCE REFERENCE | Term Source Description | Ontology/CV description. | No (repeat columns allowed) |
| INVESTIGATION | Investigation Identifier | Investigation identifier. | No |
| INVESTIGATION | Investigation Title | Investigation title. | No |
| INVESTIGATION | Investigation Description | Investigation description. | No |
| INVESTIGATION | Investigation Submission Date | Submission date (ISO8601). | No |
| INVESTIGATION | Investigation Public Release Date | Release date (ISO8601). | No |
| INVESTIGATION PUBLICATIONS | Investigation PubMed ID | PubMed IDs. | No (repeat columns allowed) |
| INVESTIGATION PUBLICATIONS | Investigation Publication DOI | DOI values. | No (repeat columns allowed) |
| INVESTIGATION PUBLICATIONS | Investigation Publication Author List | Author list. | No (repeat columns allowed) |
| INVESTIGATION PUBLICATIONS | Investigation Publication Title | Publication title. | No (repeat columns allowed) |
| INVESTIGATION PUBLICATIONS | Investigation Publication Status | Publication status. | No (repeat columns allowed) |
| INVESTIGATION CONTACTS | Investigation Person Last Name | Contact last name. | No (repeat columns allowed) |
| INVESTIGATION CONTACTS | Investigation Person First Name | Contact first name. | No (repeat columns allowed) |
| INVESTIGATION CONTACTS | Investigation Person Mid Initials | Contact middle initials. | No (repeat columns allowed) |
| INVESTIGATION CONTACTS | Investigation Person Email | Contact email. | No (repeat columns allowed) |
| INVESTIGATION CONTACTS | Investigation Person Phone | Contact phone. | No (repeat columns allowed) |
| INVESTIGATION CONTACTS | Investigation Person Fax | Contact fax. | No (repeat columns allowed) |
| INVESTIGATION CONTACTS | Investigation Person Address | Contact address. | No (repeat columns allowed) |
| INVESTIGATION CONTACTS | Investigation Person Affiliation | Contact affiliation. | No (repeat columns allowed) |
| INVESTIGATION CONTACTS | Investigation Person Roles | Contact roles. | Yes (semicolon list) |
| INVESTIGATION CONTACTS | Investigation Person Roles Term Accession Number | Role term accession(s). | Yes (semicolon list) |
| INVESTIGATION CONTACTS | Investigation Person Roles Term Source REF | Role term source(s). | Yes (semicolon list) |
| STUDY | Study Identifier | Study identifier. | No |
| STUDY | Study Title | Study title. | No |
| STUDY | Study Description | Study description. | No |
| STUDY | Study Submission Date | Submission date (ISO8601). | No |
| STUDY | Study Public Release Date | Release date (ISO8601). | No |
| STUDY | Study File Name | Study file name or URI. | No |
| STUDY DESIGN DESCRIPTORS | Study Design Type | Design type term. | No (repeat columns allowed) |
| STUDY DESIGN DESCRIPTORS | Study Design Type Term Accession Number | Design term accession. | No (repeat columns allowed) |
| STUDY DESIGN DESCRIPTORS | Study Design Type Term Source REF | Design term source. | No (repeat columns allowed) |
| STUDY PUBLICATIONS | Study PubMed ID | PubMed IDs. | No (repeat columns allowed) |
| STUDY PUBLICATIONS | Study Publication DOI | DOI values. | No (repeat columns allowed) |
| STUDY PUBLICATIONS | Study Publication Author List | Author list. | No (repeat columns allowed) |
| STUDY PUBLICATIONS | Study Publication Title | Publication title. | No (repeat columns allowed) |
| STUDY PUBLICATIONS | Study Publication Status | Publication status. | No (repeat columns allowed) |
| STUDY PUBLICATIONS | Study Publication Status Term Accession Number | Status term accession. | No (repeat columns allowed) |
| STUDY PUBLICATIONS | Study Publication Status Term Source REF | Status term source. | No (repeat columns allowed) |
| STUDY FACTORS | Study Factor Name | Factor name. | No (repeat columns allowed) |
| STUDY FACTORS | Study Factor Type | Factor type term. | No (repeat columns allowed) |
| STUDY FACTORS | Study Factor Type Term Accession Number | Factor term accession. | No (repeat columns allowed) |
| STUDY FACTORS | Study Factor Type Term Source REF | Factor term source. | No (repeat columns allowed) |
| STUDY ASSAYS | Study Assay Measurement Type | Measurement type term. | No (repeat columns allowed) |
| STUDY ASSAYS | Study Assay Measurement Type Term Accession Number | Measurement term accession. | No (repeat columns allowed) |
| STUDY ASSAYS | Study Assay Measurement Type Term Source REF | Measurement term source. | No (repeat columns allowed) |
| STUDY ASSAYS | Study Assay Technology Type | Technology type term. | No (repeat columns allowed) |
| STUDY ASSAYS | Study Assay Technology Type Term Accession Number | Technology term accession. | No (repeat columns allowed) |
| STUDY ASSAYS | Study Assay Technology Type Term Source REF | Technology term source. | No (repeat columns allowed) |
| STUDY ASSAYS | Study Assay Technology Platform | Platform name. | No (repeat columns allowed) |
| STUDY ASSAYS | Study Assay File Name | Assay file name or URI. | No (repeat columns allowed) |
| STUDY PROTOCOLS | Study Protocol Name | Protocol name. | No (repeat columns allowed) |
| STUDY PROTOCOLS | Study Protocol Type | Protocol type term. | No (repeat columns allowed) |
| STUDY PROTOCOLS | Study Protocol Type Term Accession Number | Protocol type accession. | No (repeat columns allowed) |
| STUDY PROTOCOLS | Study Protocol Type Term Source REF | Protocol type source. | No (repeat columns allowed) |
| STUDY PROTOCOLS | Study Protocol Description | Protocol description. | No (repeat columns allowed) |
| STUDY PROTOCOLS | Study Protocol URI | Protocol URI. | No (repeat columns allowed) |
| STUDY PROTOCOLS | Study Protocol Version | Protocol version. | No (repeat columns allowed) |
| STUDY PROTOCOLS | Study Protocol Parameters Name | Protocol parameter names. | Yes (semicolon list) |
| STUDY PROTOCOLS | Study Protocol Parameters Term Accession Number | Parameter term accessions. | Yes (semicolon list) |
| STUDY PROTOCOLS | Study Protocol Parameters Term Source REF | Parameter term sources. | Yes (semicolon list) |
| STUDY PROTOCOLS | Study Protocol Components Name | Protocol component names. | Yes (semicolon list) |
| STUDY PROTOCOLS | Study Protocol Components Type | Protocol component type term. | No (repeat columns allowed) |
| STUDY PROTOCOLS | Study Protocol Components Type Term Accession Number | Component type accession. | No (repeat columns allowed) |
| STUDY PROTOCOLS | Study Protocol Components Type Term Source REF | Component type source. | No (repeat columns allowed) |
| STUDY CONTACTS | Study Person Last Name | Contact last name. | No (repeat columns allowed) |
| STUDY CONTACTS | Study Person First Name | Contact first name. | No (repeat columns allowed) |
| STUDY CONTACTS | Study Person Mid Initials | Contact middle initials. | No (repeat columns allowed) |
| STUDY CONTACTS | Study Person Email | Contact email. | No (repeat columns allowed) |
| STUDY CONTACTS | Study Person Phone | Contact phone. | No (repeat columns allowed) |
| STUDY CONTACTS | Study Person Fax | Contact fax. | No (repeat columns allowed) |
| STUDY CONTACTS | Study Person Address | Contact address. | No (repeat columns allowed) |
| STUDY CONTACTS | Study Person Affiliation | Contact affiliation. | No (repeat columns allowed) |
| STUDY CONTACTS | Study Person Roles | Contact roles. | Yes (semicolon list) |
| STUDY CONTACTS | Study Person Roles Term Accession Number | Role term accession(s). | Yes (semicolon list) |
| STUDY CONTACTS | Study Person Roles Term Source REF | Role term source(s). | Yes (semicolon list) |

### Study file columns (typical)

| Column header | Description (summary) | Multiple values per column |
|---|---|---|
| Source Name | Source material identifier. | No |
| Sample Name | Sample identifier. | No |
| Protocol REF | Protocol applied to process. | No |
| Characteristics[<term>] | Material characteristics. | No |
| Material Type | Material type term. | No |
| Factor Value[<term>] | Study factor values. | No |
| Parameter Value[<term>] | Protocol parameter values. | No |
| Unit | Unit for values (qualifier). | No |
| Term Accession Number | Term accession (qualifier). | No |
| Term Source REF | Term source (qualifier). | No |
| Performer | Protocol performer (qualifier). | No |
| Date | Protocol date (qualifier). | No |
| Description | Free-text description. | No |
| Comment[<name>] | Free-text comment. | No |

### Assay file columns (typical)

| Column header | Description (summary) | Multiple values per column |
|---|---|---|
| Sample Name | Sample identifier. | No |
| Protocol REF | Protocol applied to process. | No |
| Parameter Value[<term>] | Protocol parameter values. | No |
| Performer | Protocol performer. | No |
| Date | Protocol date. | No |
| Extract Name | Extract material identifier. | No |
| Labeled Extract Name | Labeled extract identifier. | No |
| Label | Label used on extract. | No |
| Assay Name | Assay identifier. | No |
| Image File | Image data file reference. | No |
| Raw Data File | Raw data file reference. | No |
| Derived Data File | Derived data file reference. | No |
| Data Transformation Name | Data transformation process name. | No |
| Normalization Name | Normalization process name. | No |
| Characteristics[<term>] | Material characteristics. | No |
| Material Type | Material type term. | No |
| Description | Free-text description. | No |
| Term Accession Number | Term accession (qualifier). | No |
| Term Source REF | Term source (qualifier). | No |
| Unit | Unit for values (qualifier). | No |
| Comment[<name>] | Free-text comment. | No |

## mzTab-M 2.0 (Metabolomics)

mzTab-M contains **Small Molecule (SML)**, **Small Molecule Feature (SMF)**, and **Small Molecule Evidence (SME)** tables. Column order is fixed; `opt_` columns are optional extensions.

### SML (Small Molecule) columns

| Column | Description (summary) | Multiple values per column |
|---|---|---|
| SML_ID | Unique small molecule row identifier. | No |
| SMF_ID_REFS | References to SMF rows used for quantification (list). | Yes (| list) |
| database_identifier | Ambiguity-aware identifier list (prefixed by database). | Yes (| list) |
| chemical_formula | Ambiguity-aware formula list (Hill notation). | Yes (| list) |
| smiles | Ambiguity-aware SMILES list. | Yes (| list) |
| inchi | InChI list. | Yes (| list) |
| chemical_name | Chemical/common name list. | Yes (| list) |
| uri | Ambiguity-aware URI list to database entry. | Yes (| list) |
| theoretical_neutral_mass | Neutral mass list. | Yes (| list) |
| adduct_ions | Adduct list (e.g., [M+H]1+). | Yes (| list) |
| reliability | Identification confidence/ambiguity level. | No |
| best_id_confidence_measure | Best identification method (Param). | No |
| best_id_confidence_value | Best identification score (Double). | No |
| abundance_assay[1-n] | Quantitation per assay. | No (multiple columns) |
| abundance_study_variable[1-n] | Quantitation per study variable. | No (multiple columns) |
| abundance_variation_study_variable[1-n] | Variation for study variable abundance. | No (multiple columns) |
| opt_{identifier}_* | Optional extension columns. | Varies |

### SMF (Small Molecule Feature) columns

| Column | Description (summary) | Multiple values per column |
|---|---|---|
| SMF_ID | Unique feature identifier. | No |
| SME_ID_REFS | References to SME evidence rows (list). | Yes (| list) |
| SME_ID_REF_ambiguity_code | Ambiguity code for SME references. | No |
| adduct_ion | Adduct assignment for feature. | No |
| isotopomer | Isotopomer info (Param). | No |
| exp_mass_to_charge | Experimental m/z. | No |
| charge | Charge state. | No |
| retention_time_in_seconds | Apex retention time. | No |
| retention_time_in_seconds_start | Start retention time. | No |
| retention_time_in_seconds_end | End retention time. | No |
| abundance_assay[1-n] | Feature abundance per assay. | No (multiple columns) |
| opt_{identifier}_* | Optional extension columns. | Varies |

### SME (Small Molecule Evidence) columns

| Column | Description (summary) | Multiple values per column |
|---|---|---|
| SME_ID | Unique evidence identifier. | No |
| evidence_input_id | Grouping ID for evidence input (spectrum, etc.). | No |
| database_identifier | Identifier for evidence result (string). | No |
| chemical_formula | Chemical formula (string). | No |
| smiles | SMILES (string). | No |
| inchi | InChI (string). | No |
| chemical_name | Chemical/common name. | No |
| uri | URI to database entry. | No |
| derivatized_form | Derivatization description (Param). | No |
| adduct_ion | Adduct classification. | No |
| exp_mass_to_charge | Experimental m/z. | No |
| charge | Charge state. | No |
| theoretical_mass_to_charge | Theoretical m/z. | No |
| spectra_ref | Spectrum reference(s). | Yes (| list) |
| identification_method | Identification method (Param). | No |
| ms_level | MS level (Param). | No |
| id_confidence_measure[1-n] | Identification score(s). | No (multiple columns) |
| rank | Rank of this identification. | No |
| opt_{identifier}_* | Optional extension columns. | Varies |

## mzTab 1.0 (Proteomics + Small Molecule section)

mzTab 1.0 defines sections with table-specific columns. Key columns from mandatory/optional tables are summarized below.

### Small Molecule section (mzTab 1.0)

| Column | Description (summary) | Multiple values per column |
|---|---|---|
| identifier | Small molecule identifier. | No |
| chemical_formula | Chemical formula. | No |
| smiles | SMILES. | No |
| inchi_key | InChIKey. | No |
| description | Description/name. | No |
| exp_mass_to_charge | Experimental m/z. | No |
| calc_mass_to_charge | Calculated m/z. | No |
| charge | Charge state. | No |
| retention_time | Retention time (seconds, unless unit defined). | Yes (| list) |
| taxid | Taxonomy ID. | No |
| species | Species name. | No |
| database | Database name. | No |
| database_version | Database version. | No |
| spectra_ref | Spectrum reference. | No |
| search_engine | Search engine used. | No |
| best_search_engine_score[1-n] | Best scores. | No (multiple columns) |
| modifications | Modifications (if relevant). | Yes (comma list) |
| smallmolecule_abundance_assay[1-n] | Abundance per assay. | No (multiple columns) |
| smallmolecule_abundance_study_variable[1-n] | Abundance per study variable. | No (multiple columns) |
| smallmolecule_stdev_study_variable[1-n] | Abundance stdev. | No (multiple columns) |
| smallmolecule_std_error_study_variable[1-n] | Abundance std error. | No (multiple columns) |
| opt_{identifier}_* | Optional extension columns. | Varies |
| reliability | Reliability score. | No |
| uri | External reference URI. | No |

### Protein / Peptide / PSM sections (mzTab 1.0)

Selected common columns for identification/quantification (full tables in spec):

| Column | Description (summary) | Multiple values per column |
|---|---|---|
| accession | Protein accession (PRT). | No |
| sequence | Peptide/PSM sequence (PEP/PSM). | No |
| modifications | Modifications list. | Yes (comma list) |
| retention_time / retention_time_window | Retention time and window. | Yes (| list) |
| mass_to_charge / exp_mass_to_charge / calc_mass_to_charge | m/z values. | No |
| charge | Charge state. | No |
| spectra_ref | Spectrum reference. | No |
| search_engine / search_engine_score[1-n] | Search method and scores. | No (scores use multiple columns) |
| abundance_* | Abundances per assay or study variable. | No (multiple columns) |
| opt_{identifier}_* | Optional extension columns. | Varies |
| reliability | Reliability score. | No |
| uri | External reference URI. | No |

## MAF (Metabolite Annotation File) - LC-MS results

From MetaboLights MAF guidance (LC-MS/GC-MS MAF). Only LC-MS results are mapped here.

| Column | Description (summary) | Multiple values per column |
|---|---|---|
| database_identifier | Stable external accession for compound/feature. | No |
| chemical_formula | Molecular formula. | No |
| smiles | SMILES string. | No |
| inchi | Full InChI string (not InChIKey). | No |
| metabolite_identification | Human-readable metabolite name or feature label. | No |
| mass_to_charge | Precursor/parent/feature m/z (numeric). | No |
| fragmentation | Fragment/product ion m/z values. | Yes (comma list) |
| modifications | Adducts/derivatisation. | Yes (comma list) |
| charge | Observed charge state. | No |
| retention_time | Chromatographic RT (numeric). | No |
| taxid | NCBI Taxonomy ID. | No |
| species | Species name. | No |
| database | Database/library name or secondary ID. | No |
| database_version | Database version or URL. | No |
| reliability | Confidence/MSI level. | No |
| uri | Direct URL/URI to record/evidence. | No |
| search_engine | Identification software/tool. | No |
| search_engine_score | Primary identification score. | No |
| smallmolecule_abundance_sub | Aggregated abundance (subject/condition). | No |
| smallmolecule_abundance_stdev_sub | Stdev of aggregated abundance. | No |
| smallmolecule_abundance_std_error_sub | Std error of aggregated abundance. | No |
| SampleName* | Per-sample abundance columns (one per sample). | No (multiple columns) |

## Cross-format mapping (same context)

This table links columns that represent comparable concepts across ISA-Tab, mzTab-M, and mzTab 1.0.

| Concept | ISA-Tab column(s) | mzTab-M column(s) | mzTab 1.0 column(s) | MAF (LC-MS) column(s) |
|---|---|---|---|---|
| Chemical identifier |  | `database_identifier` | `identifier` | `database_identifier` |
| Chemical formula |  | `chemical_formula` | `chemical_formula` | `chemical_formula` |
| SMILES |  | `smiles` | `smiles` | `smiles` |
| InChI / InChIKey |  | `inchi` | `inchi_key` | `inchi` |
| Chemical name / description |  | `chemical_name` | `description` | `metabolite_identification` |
| External URI |  | `uri` | `uri` | `uri` |
| Charge |  | `charge` | `charge` | `charge` |
| Experimental m/z |  | `exp_mass_to_charge` | `exp_mass_to_charge` / `mass_to_charge` | `mass_to_charge` |
| Retention time |  | `retention_time_in_seconds*` | `retention_time` / `retention_time_window` | `retention_time` |
| Identification method |  | `identification_method` | `search_engine` | `search_engine` |
