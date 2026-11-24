"""Factor name -> category (same list as factor/INSTRUCTIONS.md, plus 'group' for unspecific names). First match wins."""
import re
RULES = [
    ("technical", r"replicate|batch|injection|run ?order|polarity|ion ?mode|instrument|column|extraction|platform|plate|acquisition|method|analytical|qc|quality|blank|sample ?prep|solvent|chromatograph|ms mode|dilution|normaliz|lab\b|storage|freeze|pool|standard|order|assay|fraction"),
    ("subject", r"subject|patient$|animal$|patient ?id|individual|participant|donor|animal ?id|mouse ?id|\bid\b|volunteer|family|twin|pair"),
    ("sex", r"\bsex\b|gender"),
    ("age", r"\bage\b|age[ _(]|developmental|life ?stage|gestation|trimester|stage"),
    ("time", r"time|day|week|month|hour|year|season|duration|kinetic|period|visit|date|phase|circadian|zeitgeber|\bzt\b|harvest|post[- ]"),
    ("diet", r"diet|feed|food|nutri|fasting|fasted|fed\b|meal|supplement|intake|calori|milk|probiotic|prebiotic|fiber|fibre|vitamin|drink|coffee|alcohol"),
    ("microbiome", r"coloni|germ|microbio|gnotobio|co-?culture|bacteri|inocul|antibiotic|fmt"),
    ("disease", r"disease|diagnos|health|infect|tumou?r|cancer|patholog|status|case|control|phenotype|clinical|syndrome|diabet|obes|bmi|severity|outcome|surviv|cohort|risk|injury|stress|virus|covid|sepsis|lesion|grade|stage|mortality|response|symptom|disorder|condition"),
    ("genotype", r"genotype|strain|mutant|mutation|knock|variant|cultivar|variety|\bline\b|cell ?line|allele|transgen|breed|clone|gene|accession|ecotype|isolate|\bko\b|wild"),
    ("species", r"species|organism|taxon|host|genus|plant\b"),
    ("tissue", r"tissue|organ\b|organ |sample ?source|sample ?type|sample_type|matrix|biofluid|biospecimen|specimen|body|cell ?type|compartment|site|part|region|source|material|fluid|anatom"),
    ("treatment", r"treat|drug|dose|dosage|concentration|compound|agent|exposure|intervention|inhibit|stimul|administ|therapy|medic|surgery|vaccin|irradiat|radiation|toxic|chemical|inject|agonist|ligand|perturb|challenge|exercise|training|smok|sirna|transfect|knockdown|arm\b"),
    ("environment", r"medi(a|um)|temperature|location|depth|geograph|country|region|climate|light|oxygen|hypoxi|\bph\b|salin|soil|habitat|altitude|carbon|nitrogen|substrate|growth|culture|environment|water|origin|farm|field|station|city|population|ethnic|race|latitude|humidity|drought|nutrient"),
    ("group", r"group|factor|experiment|class|type|categor|arm|set|label|name|description|design|study"),
]
RULES = [(c, re.compile(p)) for c, p in RULES]
def cat(name):
    s = str(name).lower().replace("_", " ")
    for c, p in RULES:
        if p.search(s): return c
    return "other"
