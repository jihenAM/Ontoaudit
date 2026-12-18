"""Propose an ontology binding automatically from the TCAV results.

The binding (bindings/*.yaml) tells ontoaudit which properties and classes of an
ontology play the roles of symptom, shape and colour, which class is the root of
the diseases, and which property groups features that occur together. Writing it
by hand needs some knowledge of how the ontology is modelled. This module
proposes it from two things ontoaudit already has:

  * the class names of the TCAV table (the diseases the model predicts), and
  * the concept names, each with its family (colour / shape / texture or symptom)
    when the table has a family column.

Families other than colour, shape and texture/symptom (e.g. 'border' in a medical
dataset) become feature kinds of their own (hasBorder). Their property and root are
found from the structure of the ontology, as for the plant kinds when names do not
help, and their role is set to 'decisive' and marked for review: whether a kind
decides the outcome or is only informative is the user's judgement.

Rules (each line of the proposed binding is marked for review if it is uncertain):

  disease_root      deepest named class that is a superclass of every mapped disease
  feature roots     for each family, the concepts that the ontology's own property
                    ranges do not already cover are mapped to classes; the deepest
                    common superclass of these classes becomes an extra root, unless
                    it would also cover concepts of another family or a disease
                    (then the direct parents of the concepts are used)
  properties        detected by local name (hasSymptom, hasShape*, hasColor); if a
                    family has none, the property whose fillers lie under that
                    family's roots in the disease definitions is used
  group_properties  properties of the disease definitions whose filler is an
                    anonymous expression holding feature restrictions
  strip_prefixes    ontology-side prefixes found when a concept name only matches the
                    end of a class name (shapeEarlyBlight -> LeafOutline_EarlyBlight)

Usage:
  python -m ontoaudit.infer_binding --tcav tcav.csv --ontology onto.owl \
      [--mapping class_mapping.csv] --out proposed_binding.yaml
"""
from __future__ import annotations

import argparse
import re

import pandas as pd
import rdflib
from rdflib import OWL, RDF, RDFS
from rdflib.collection import Collection

from .ontology import FEATURES, Ontology, OntologyBinding, kind_label, local

FAMILY_TO_KIND = {"color": "hasColor", "colour": "hasColor", "shape": "hasShape",
                  "texture": "hasSymptom", "symptom": "hasSymptom", "lesion": "hasSymptom"}
CONCEPT_PREFIXES = ["color", "colour", "shape", "texture", "symptom", "lesion", "sym", "shp", "col"]


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


class BindingProposer:
    def __init__(self, ontology_path: str, tcav: pd.DataFrame, class_mapping: pd.DataFrame | None = None):
        self.onto = Ontology(ontology_path, OntologyBinding())     # auto-detection only
        self.g = self.onto.g
        self.df = tcav
        self.review: dict[str, str] = {}      # binding key -> reason for review
        self.log: list[str] = []
        named = set(self.g.subjects(RDF.type, OWL.Class))
        for a, b in self.g.subject_objects(RDFS.subClassOf):   # classes only used in axioms
            named |= {a, b}
        named |= set(self.g.subjects(OWL.equivalentClass, None))   # classes defined only by equivalence
        self.named = [c for c in named if isinstance(c, rdflib.URIRef) and c != OWL.Thing]
        self.index: dict[str, set] = {}
        for c in self.named:
            for n in [local(c)] + [str(l) for l in self.g.objects(c, RDFS.label)]:
                self.index.setdefault(norm(n), set()).add(c)
        manual = {}
        if class_mapping is not None:
            for _, r in class_mapping.iterrows():
                if r.get("kind", "class") == "class":
                    manual[str(r["name"])] = rdflib.URIRef(str(r["iri"]))
        self.diseases = self._map_classes(manual)

    # ------------------------------------------------------------ name matching
    def _lookup(self, name: str) -> set:
        return set(self.index.get(norm(name), set()))

    def _map_classes(self, manual) -> dict[str, rdflib.URIRef]:
        out = {}
        for n in sorted(self.df["class"].astype(str).unique()):
            if n in manual:
                out[n] = manual[n]
                continue
            hits = self._lookup(n)
            if len(hits) == 1:
                out[n] = hits.pop()
            else:
                self.log.append(f"class {n!r}: {'no' if not hits else 'ambiguous'} match "
                                f"(give it in the class mapping CSV)")
        return out

    @staticmethod
    def kind_of_family(v: str) -> str | None:
        """'color' -> hasColor ...; any other family name -> has<Family> (border -> hasBorder)."""
        v = str(v).strip()
        if not v or v.lower() in ("nan", "none", "other", "random"):
            return None
        if v.lower() in FAMILY_TO_KIND:
            return FAMILY_TO_KIND[v.lower()]
        parts = re.split(r"[^A-Za-z0-9]+", v)
        name = "".join(p[:1].upper() + p[1:] for p in parts if p)
        return "has" + name if name else None

    def _family(self) -> dict[str, str | None]:
        col = next((c for c in ("family_file", "concept_family", "family") if c in self.df.columns), None)
        fam = {}
        self.family_names: dict[str, set] = {}
        for c in self.df["concept"].astype(str).unique():
            f = None
            if col:
                v = self.df.loc[self.df["concept"] == c, col].astype(str).iloc[0]
                f = self.kind_of_family(v)
                if f is not None:
                    self.family_names.setdefault(f, set()).add(v.strip().lower())
            if f is None:              # family from a name prefix (colorBrown, shape_x)
                for p, k in (("colou?r", "hasColor"), ("shape", "hasShape"), ("shp", "hasShape"),
                             ("col", "hasColor"), ("sym", "hasSymptom")):
                    if re.match(rf"^{p}[_A-Z]", c) or re.match(rf"^{p}_", c):
                        f = k
                        break
            fam[c] = f
        return fam

    def _strip(self, name: str, used: set | None = None) -> str:
        n = name
        for p in sorted(CONCEPT_PREFIXES, key=len, reverse=True):
            m = re.match(rf"^(?i:{p})(_|(?=[A-Z]))", n)
            if m and len(n) > m.end():
                if used is not None:
                    used.add(p.lower())
                return n[m.end():]
        return n

    def _map_concepts(self, fam) -> tuple[dict[str, rdflib.URIRef], list[str]]:
        """concept name -> class; also returns the prefixes that had to be removed
        (concept side: sym_, colour...; ontology side: LeafOutline_...)."""
        disease_iris = set(self.diseases.values())
        out, prefixes = {}, set()
        for c in fam:
            used: set = set()
            for cand in (c, self._strip(c, used)):
                hits = self._lookup(cand) - disease_iris
                if len(hits) == 1:
                    out[c] = hits.pop()
                    if cand != c:          # matched only after removing a concept-side prefix
                        prefixes |= used
                    break
            else:   # suffix match: LeafOutline_EarlyBlight for shapeEarlyBlight
                s = norm(self._strip(c))
                hits = [x for x in self.named if norm(local(x)).endswith(s) and norm(local(x)) != s
                        and x not in disease_iris]
                if len(hits) == 1:
                    out[c] = hits[0]
                    pre = local(hits[0])[: len(local(hits[0])) - len(self._strip(c))].rstrip("_")
                    if pre:
                        prefixes.add(pre)
        return out, sorted(prefixes)

    # ------------------------------------------------------------- hierarchy
    def _parents(self, x):
        """named superclasses: rdfs:subClassOf, and named classes that are conjuncts of an
        equivalentClass definition ('D == WheatDisease and ...')."""
        out = [s for s in self.g.objects(x, RDFS.subClassOf) if isinstance(s, rdflib.URIRef)]
        for e in self.g.objects(x, OWL.equivalentClass):
            lst = self.g.value(e, OWL.intersectionOf) if not isinstance(e, rdflib.URIRef) else None
            if lst is not None:
                out += [m for m in Collection(self.g, lst) if isinstance(m, rdflib.URIRef)]
        return out

    def _ancestors(self, c) -> dict:
        """named superclass -> distance (c itself at 0)."""
        dist = {c: 0}
        frontier = [c]
        while frontier:
            x = frontier.pop(0)
            for s in self._parents(x):
                if s not in dist:
                    dist[s] = dist[x] + 1
                    frontier.append(s)
        return dist

    def _lca(self, classes) -> rdflib.URIRef | None:
        classes = list(classes)
        if not classes:
            return None
        anc = [self._ancestors(c) for c in classes]
        common = set(anc[0]).intersection(*anc[1:]) - {OWL.Thing}
        if not common:
            return None
        return min(common, key=lambda x: sum(a[x] for a in anc))

    # -------------------------------------------------------------- proposal
    def propose(self) -> dict:
        b: dict = {"name": self.onto.name}
        # disease root
        if len(self.diseases) >= 2:
            root = self._lca(self.diseases.values())
            if root is not None:
                b["disease_root"] = local(root)
                self.log.append(f"disease_root: {local(root)} (common superclass of "
                                f"{len(self.diseases)} mapped classes)")
            else:
                self.log.append("disease_root: none (the mapped classes share no named superclass "
                                "through rdfs:subClassOf; all defined classes are read)")
        # feature roots
        fam = self._family()
        cmap, onto_prefixes = self._map_concepts(fam)
        unmatched = [c for c in fam if c not in cmap]
        if unmatched:
            self.log.append(f"concepts with no ontology class (ignored for the binding): {', '.join(unmatched)}")
        extra = sorted({k for k in fam.values() if k is not None and k not in FEATURES})
        kinds = list(FEATURES) + extra
        by_kind = {k: {cmap[c] for c in cmap if fam[c] == k} for k in kinds}
        disease_iris = set(self.diseases.values())
        features: dict = {}
        for kind in kinds:
            if kind in FEATURES:
                props = sorted(local(p) for p, k in self.onto.feature_props.items() if k == kind)
                if not props and not by_kind[kind] and extra:
                    continue      # a plant kind that neither the table nor the ontology uses
            else:   # a property named after the kind (hasBorder), if the ontology has one
                props = sorted(local(p) for p in self.g.subjects(RDF.type, OWL.ObjectProperty)
                               if isinstance(p, rdflib.URIRef) and norm(local(p)) == norm(kind))
                if not by_kind[kind]:
                    self.log.append(f"{kind}: no concept of this family matches an ontology class")
                    continue
            entry: dict = {}
            if props:
                entry["properties"] = props
            uncovered = {c for c in by_kind[kind] if self.onto.kind_of_class(c) != kind}
            roots: list[str] = []
            if uncovered:
                other = set().union(*(by_kind[k] for k in kinds if k != kind)) | disease_iris
                lca = self._lca(uncovered)
                if lca is not None and not (self.onto.subclasses(lca) & other):
                    roots = [local(lca)]
                else:
                    roots = sorted({local(s) for c in uncovered for s in self.g.objects(c, RDFS.subClassOf)
                                    if isinstance(s, rdflib.URIRef)})
                    self.review[f"{kind}.roots"] = "no common superclass that is specific to this family"
                self.log.append(f"{kind}: roots {roots} added for "
                                f"{', '.join(sorted(local(c) for c in uncovered))}")
            if roots:
                entry["roots"] = roots
            if not props:
                p = self._property_for(kind, entry.get("roots", []))
                if p:
                    entry["properties"] = [p]
                    self.review[f"{kind}.properties"] = "found from the disease definitions, not by name"
                else:
                    self.review[f"{kind}.properties"] = "no property found"
            if entry and kind not in FEATURES:
                entry["role"] = "decisive"
                self.review[f"{kind}.role"] = ("decisive (decides the outcome) or informative "
                                               "(only reported, like colour)?")
                names = sorted(self.family_names.get(kind, set()))
                if names and names != [norm(kind_label(kind))]:
                    entry["families"] = names
            if entry:
                features[kind] = entry
        b["features"] = features
        gp = self._group_properties(features)
        if gp:
            b["group_properties"] = gp
        n_and = self._conjunctions_in_fillers(features)
        if n_and:
            b["conjunction_in_filler"] = "or"
            self.review["conjunction_in_filler"] = (
                f"{n_and} feature fillers are intersections (e.g. hasColor some (A and B)); "
                "they are read as alternatives: check that this fits the ontology")
        default = ["color", "colour", "shape", "texture"]
        extra = [p for p in onto_prefixes if p.lower() not in default]
        if extra:
            b["strip_prefixes"] = default + extra
        return b

    def _restrictions(self, expr):
        """(property, filler) pairs of an expression, through intersections and unions."""
        if isinstance(expr, rdflib.URIRef):
            return
        for key in (OWL.intersectionOf, OWL.unionOf):
            lst = self.g.value(expr, key)
            if lst is not None:
                for m in Collection(self.g, lst):
                    yield from self._restrictions(m)
        p, f = self.g.value(expr, OWL.onProperty), self.g.value(expr, OWL.someValuesFrom)
        if p is not None and f is not None:
            yield p, f

    def _definitions(self):
        for d in self.diseases.values():
            for pred in (OWL.equivalentClass, RDFS.subClassOf):
                for e in self.g.objects(d, pred):
                    yield e

    def _property_for(self, kind, root_names) -> str | None:
        roots = [self.onto.iri(r) for r in root_names]
        under = set().union(*(self.onto.subclasses(r) for r in roots)) if roots else set()
        counts: dict = {}
        for e in self._definitions():
            for p, f in self._restrictions(e):
                if self.onto._named(f) & under:
                    counts[local(p)] = counts.get(local(p), 0) + 1
        return max(counts, key=counts.get) if counts else None

    def _conjunctions_in_fillers(self, features) -> int:
        """Number of feature restrictions whose filler is an intersection of classes,
        also inside group restrictions."""
        fprops = {p for k in features.values() for p in k.get("properties", [])}
        n, todo = 0, list(self._definitions())
        while todo:
            e = todo.pop()
            for p, f in self._restrictions(e):
                if local(p) in fprops:
                    if self.g.value(f, OWL.intersectionOf) is not None:
                        n += 1
                elif not isinstance(f, rdflib.URIRef):
                    todo.append(f)
        return n

    def _group_properties(self, features) -> list[str]:
        fprops = {p for k in features.values() for p in k.get("properties", [])}
        out = set()
        for e in self._definitions():
            for p, f in self._restrictions(e):
                if local(p) in fprops or isinstance(f, rdflib.URIRef):
                    continue
                if any(local(q) in fprops for q, _ in self._restrictions(f)) or \
                        self.g.value(f, OWL.intersectionOf) is not None:
                    out.add(local(p))
        return sorted(out)


def to_yaml(b: dict, review: dict, log: list[str]) -> str:
    lines = ["# Proposed automatically by ontoaudit.infer_binding from the TCAV class and concept names.",
             "# Check the lines marked REVIEW, then pass this file with --binding."]
    lines += [f"#   {l}" for l in log]
    lines.append(f"name: {b['name']}")
    if "disease_root" in b:
        lines.append(f"disease_root: {b['disease_root']}")
    lines.append("features:")
    for kind, e in b["features"].items():
        parts = []
        if "properties" in e:
            parts.append(f"properties: [{', '.join(e['properties'])}]")
        if "roots" in e:
            parts.append(f"roots: [{', '.join(e['roots'])}]")
        if "role" in e:
            parts.append(f"role: {e['role']}")
        if "families" in e:
            parts.append(f"families: [{', '.join(e['families'])}]")
        flag = "; ".join(v for k, v in review.items() if k.split(".")[0] == kind)
        lines.append(f"  {kind}: {{{', '.join(parts)}}}" + (f"   # REVIEW: {flag}" if flag else ""))
    if "group_properties" in b:
        lines.append(f"group_properties: [{', '.join(b['group_properties'])}]")
    if "strip_prefixes" in b:
        lines.append(f"strip_prefixes: [{', '.join(b['strip_prefixes'])}]")
    if "conjunction_in_filler" in b:
        lines.append(f"conjunction_in_filler: {b['conjunction_in_filler']}"
                     + (f"   # REVIEW: {review['conjunction_in_filler']}" if "conjunction_in_filler" in review else ""))
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tcav", required=True)
    ap.add_argument("--ontology", required=True)
    ap.add_argument("--mapping", help="CSV kind,name,iri for class names that cannot be matched by name")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    df = pd.read_csv(a.tcav) if not a.tcav.endswith(".parquet") else pd.read_parquet(a.tcav)
    m = pd.read_csv(a.mapping) if a.mapping else None
    p = BindingProposer(a.ontology, df, m)
    text = to_yaml(p.propose(), p.review, p.log)
    with open(a.out, "w") as f:
        f.write(text)
    print(text)


if __name__ == "__main__":
    main()
