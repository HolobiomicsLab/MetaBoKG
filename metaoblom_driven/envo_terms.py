"""ENVO classes from Ontology/envo.owl -> envo_terms.tsv (id, label, synonyms, is_biome, is_material), and a search for the agents:
  python metaoblom_driven/envo_terms.py build
  python metaoblom_driven/envo_terms.py search "coral reef" [--biome | --material]
"""
import os, re, sys, csv
import xml.etree.ElementTree as ET
W = os.path.dirname(os.path.abspath(__file__)); OUT = f"{W}/envo_terms.tsv"
NS = {"owl": "http://www.w3.org/2002/07/owl#", "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#", "rdfs": "http://www.w3.org/2000/01/rdf-schema#", "oio": "http://www.geneontology.org/formats/oboInOwl#"}
RDF = "{%s}" % NS["rdf"]
def build():
    root = ET.parse("Ontology/envo.owl").getroot(); T = {}; parents = {}
    for c in root.findall("owl:Class", NS):
        iri = c.get(RDF + "about")
        if not iri or "/obo/ENVO_" not in iri: continue
        if c.find("owl:deprecated", NS) is not None: continue
        lab = c.find("rdfs:label", NS)
        if lab is None or not lab.text: continue
        i = iri.rsplit("/", 1)[1].replace("_", ":")
        syn = [s.text for k in ("hasExactSynonym", "hasRelatedSynonym", "hasBroadSynonym", "hasNarrowSynonym") for s in c.findall(f"oio:{k}", NS) if s.text]
        T[i] = (lab.text.strip(), syn)
        parents[i] = [p.get(RDF + "resource").rsplit("/", 1)[1].replace("_", ":") for p in c.findall("rdfs:subClassOf", NS) if p.get(RDF + "resource")]
    def under(i, top, seen=()):
        return i == top or any(under(p, top, seen + (i,)) for p in parents.get(i, []) if p not in seen)
    is_biome = lambda i: under(i, "ENVO:00000428"); is_mat = lambda i: under(i, "ENVO:00010483")
    with open(OUT, "w", newline="") as f:
        w = csv.writer(f, delimiter="\t"); w.writerow(["id", "label", "synonyms", "is_biome", "is_material"])
        for i, (l, s) in sorted(T.items()): w.writerow([i, l, "|".join(s), int(is_biome(i)), int(is_mat(i))])
    print(len(T), "terms,", sum(is_biome(i) for i in T), "biomes,", sum(is_mat(i) for i in T), "materials")
def search(q, biome=False, material=False):
    words = [w for w in re.split(r"\W+", q.lower()) if w]
    for r in csv.DictReader(open(OUT), delimiter="\t"):
        if biome and r["is_biome"] != "1": continue
        if material and r["is_material"] != "1": continue
        txt = (r["label"] + " " + r["synonyms"]).lower()
        if all(w in txt for w in words): print(r["id"], r["label"], "[biome]" if r["is_biome"] == "1" else "[material]" if r["is_material"] == "1" else "", ("syn: " + r["synonyms"][:80]) if r["synonyms"] else "", sep="\t")
if __name__ == "__main__":
    if sys.argv[1] == "build": build()
    else: search(sys.argv[2], "--biome" in sys.argv, "--material" in sys.argv)
