# GNPS Results — Column to Knowledge Graph Node Mapping

This document maps each column of GNPS result TSV files to the corresponding node in the MetaBoKG data model.
Two GNPS workflows are covered:

- **FBMN** — Feature-Based Molecular Networking
- **Classical MN** — Classical Molecular Networking

---

## Node legend & keys

The **key** column indicates which data column(s) uniquely identify an instance of the node and are used to mint the URI.

| Node | Fill colour | Key column(s) | Notes |
|---|---|---|---|
| `ncbitaxon:cellular organisms` | white | `Organism` | Maps to an NCBI Taxonomy term |
| `Study` | green (`#d5e8d4`) | `full_CCMS_path` (MSV… prefix) / `PI` + `Data_Collector` | Dataset-level provenance |
| `Collection` | white | *(from external metadata)* | Not present in these files |
| `Extraction` | white | *(from external metadata)* | Not present in these files |
| `Sample` | yellow (`#fff2cc`) | `Compound_Source` | Biological or commercial origin |
| `Assay` | purple (`#e1d5e7`) | *(from external metadata)* | Links sample → instrument |
| `Experimental protocol` | purple (`#e1d5e7`) | *(from external metadata)* | Protocol document |
| `Mass spectrometer` | yellow (`#fff2cc`) | `Instrument` + `Ion_Source` + `IonMode` | Composite key |
| `Scan` | pink (`#f8cecc`) | `FileScanUniqueID` (`#Scan#` / `scan` + `SpectrumFile` / `full_CCMS_path`) | One scan per precursor selection event |
| `Mass spectrum` | pink (`#f8cecc`) | `SpectrumID` | CCMSLIB identifier |
| `Pre-processing` | grey (`#f5f5f5`) | *(from external metadata)* | Not present in these files |
| `Pre-processing software` | white | *(from external metadata)* | Not present in these files |
| `Feature` | blue (`#dae8fc`) | `FileScanUniqueID` | Chromatographic / spectral feature |
| `Information processing` | teal (`#C7E9E2`) | *(from external metadata)* | Not present in these files |
| `Annotation method` | teal (`#C7E9E2`) | `FileScanUniqueID` + `LibraryName` | One annotation per (scan, library) pair |
| `Annotation software` | white | `UpdateWorkflowName` | GNPS workflow name |
| `Molecule` | orange (`#ffe6cc`) | `InChIKey` | Universal chemical identifier |

---

## Column → Node mapping

Columns present in both workflows share the same mapping.
Columns exclusive to one workflow are indicated in the **Workflow** column.

| Column | Example value (FBMN) | Example value (Classical MN) | Node | Workflow | Rationale |
|---|---|---|---|---|---|
| `SpectrumID` | `CCMSLIB00006691499` | `CCMSLIB00003117055` | **Mass spectrum** | both | Unique CCMS library spectrum identifier |
| `Compound_Name` | `DL-PHENYLALANINE` | `PC(15:0/16:1); [M+H]+ C39H77N1O8P1` | **Molecule** | both | Human-readable name of the annotated molecule |
| `Ion_Source` | `LC-ESI` | `LC-ESI` | **Mass spectrometer** | both | Ionization source / inlet type |
| `Instrument` | `Orbitrap` | `HCD; Velos` | **Mass spectrometer** | both | Instrument model used for acquisition |
| `Compound_Source` | `commercial` | `Commercial` | **Sample** | both | Origin of the reference compound |
| `PI` | `Trent Northen` | `Thomas Metz` | **Study** | both | Principal investigator |
| `Data_Collector` | `JGI:198182` | `Thomas Metz` | **Study** | both | Person / entity who deposited the data |
| `Adduct` | `M+H` | `M+H` | **Scan** | both | Adduct form of the precursor ion |
| `Precursor_MZ` | `166.086` | `717.531` | **Scan** | both | Precursor ion m/z selected for fragmentation |
| `ExactMass` | `0.0` | `0.0` | **Molecule** | both | Theoretical monoisotopic mass |
| `Charge` | `1` | `1` | **Scan** | both | Charge state of the precursor |
| `CAS_Number` | `N/A` | *(empty)* | **Molecule** | both | CAS registry number |
| `Pubmed_ID` | `N/A` | *(empty)* | **Molecule** | both | PubMed reference for the compound |
| `Smiles` | `NC(Cc1ccccc1)C(=O)O` | *(empty)* | **Molecule** | both | SMILES structural string |
| `INCHI` | `InChI=1S/…` | *(empty)* | **Molecule** | both | InChI structural identifier |
| `INCHI_AUX` | `N/A` | *(empty)* | **Molecule** | both | Auxiliary InChI layer |
| `Library_Class` | `3` | `1` | **Annotation method** | both | Numeric confidence class of the library entry |
| `IonMode` | `Positive` | `Positive` | **Mass spectrometer** | both | Ionization polarity |
| `UpdateWorkflowName` | `UPDATE-SINGLE-ANNOTATED-BRONZE` | `UPDATE-SINGLE-ANNOTATED-GOLD` | **Annotation software** | both | Workflow that created / updated the library entry |
| `LibraryQualityString` | `Bronze` | `Gold` | **Annotation method** | both | Human-readable quality tier |
| `#Scan#` | `159` | — | **Scan** | **FBMN only** | Scan index within the feature-based spectrum file |
| `scan` | — | `4349` | **Scan** | **Classical MN only** | Scan index within the raw mzXML/mzML file |
| `SpectrumFile` | `specs_ms.mgf` | `temp/spec-12590.mzXML` | **Mass spectrum** | both | File containing the query spectrum |
| `LibraryName` | `lib-00011.mgf` | `lib-00012.mgf` | **Annotation method** | both | Spectral library used for the match |
| `MQScore` | `0.9970` | `0.9910` | **Annotation method** | both | Cosine similarity score of the match |
| `Organism` | `BERKELEY-LAB` | `PNNL-LIPIDS-POSITIVE` | **ncbitaxon:cellular organisms** | both | Organism / source organism of the sample |
| `TIC_Query` | `32770000.0` | `447984.0` | **Scan** | both | Total ion current of the query scan |
| `RT_Query` | `90.99` | `2173.35` | **Scan** | both | Retention time of the query scan |
| `MZErrorPPM` | `0.184` | `1401.49` | **Annotation method** | both | Mass accuracy error (ppm) |
| `SharedPeaks` | `9` | `12` | **Annotation method** | both | Number of shared fragment ions |
| `MassDiff` | `3.05e-05` | `1.006` | **Annotation method** | both | Absolute mass difference between query and library precursor |
| `LibMZ` | `166.086` | `717.531` | **Mass spectrum** | both | Precursor m/z of the matched library spectrum |
| `SpecMZ` | `166.086` | `718.537` | **Scan** | both | Precursor m/z of the query scan |
| `SpecCharge` | `1` | `1` | **Scan** | both | Charge state recorded in the query spectrum |
| `FileScanUniqueID` | `spectra_filtered/specs_ms.mgf159` | `temp/spec-12590.mzXML4349` | **Scan** | both | Globally unique identifier (file path + scan index) → **key for Scan & Feature** |
| `NumberHits` | `1` | `1` | **Annotation method** | both | Total library hits returned for this query |
| `full_CCMS_path` | — | `MSV000078780/ccms_peak/…mzXML` | **Study** + **Mass spectrum** | **Classical MN only** | Full path to the raw file; MSV… prefix identifies the Study |
| `tags` | *(empty)* | *(empty)* | **Molecule** | both | User-defined tags |
| `MoleculeExplorerDatasets` | `0` | `35` | **Study** | both | Datasets in which the molecule appears (Molecule Explorer) |
| `MoleculeExplorerFiles` | `0` | `1587` | **Study** | both | Files in which the molecule appears (Molecule Explorer) |
| `InChIKey` | `COLNVLDHVKWLRT-UHFFFAOYSA-N` | *(empty)* | **Molecule** | both | Full InChIKey → **key for Molecule** |
| `InChIKey-Planar` | `COLNVLDHVKWLRT` | *(empty)* | **Molecule** | both | Connectivity-layer InChIKey (first block) |
| `superclass` | `Organic acids and derivatives` | *(empty)* | **Molecule** | both | ClassyFire chemical superclass |
| `class` | `Carboxylic acids and derivatives` | *(empty)* | **Molecule** | both | ClassyFire chemical class |
| `subclass` | `Amino acids, peptides, and analogues` | *(empty)* | **Molecule** | both | ClassyFire chemical subclass |
| `npclassifier_superclass` | `Small peptides` | *(empty)* | **Molecule** | both | NPClassifier biosynthetic superclass |
| `npclassifier_class` | `Aminoacids` | *(empty)* | **Molecule** | both | NPClassifier biosynthetic class |
| `npclassifier_pathway` | `Amino acids and Peptides\|…` | *(empty)* | **Molecule** | both | NPClassifier biosynthetic pathway(s) |
| `internalFilename` | `specs_ms.mgf` | — | **Mass spectrum** | **FBMN only** | Internal GNPS file reference |

---

## Summary count by node

| Node | FBMN columns | Classical MN columns |
|---|---|---|
| **Molecule** | 16 | 12 |
| **Scan** | 10 | 10 |
| **Annotation method** | 8 | 8 |
| **Mass spectrum** | 4 | 4 |
| **Study** | 3 | 4 |
| **Mass spectrometer** | 3 | 3 |
| **ncbitaxon:cellular organisms** | 1 | 1 |
| **Sample** | 1 | 1 |
| **Annotation software** | 1 | 1 |
| **Feature** | 0 | 0 |
| **Collection** | 0 | 0 |
| **Extraction** | 0 | 0 |
| **Assay** | 0 | 0 |
| **Pre-processing** | 0 | 0 |
| **Pre-processing software** | 0 | 0 |
| **Experimental protocol** | 0 | 0 |
| **Information processing** | 0 | 0 |

> Nodes with 0 columns are populated from other data sources (e.g. PanReDU metadata, ISA-Tab files) and are not directly present in GNPS result files.

---

## Workflow-level column differences

| Column | FBMN | Classical MN |
|---|---|---|
| Scan index column name | `#Scan#` | `scan` |
| Spectrum file reference | `SpectrumFile` + `internalFilename` | `SpectrumFile` + `full_CCMS_path` |
| Raw file path (dataset ID) | *(absent — derived externally)* | `full_CCMS_path` |
