"""Read disease expectations from any OWL disease ontology that describes
diseases with symptom, shape and colour properties.

The tool works with three *feature kinds*. Their canonical keys are kept as
hasSymptom / hasShape / hasColor (the names used by TomatoDCO); an
**ontology binding** (bindings/*.yaml) says which properties and class roots of a
given ontology belong to each kind:

    hasSymptom  <- TomatoDCO:hasSymptom ;  RiceDO:hasSymptom + classes under SymptomCharacteristic
    hasShape    <- TomatoDCO:hasShape   ;  RiceDO:hasShape, hasShapeOfSymptomAbnormality
    hasColor    <- TomatoDCO:hasColor   ;  RiceDO:hasColor

Without a binding the properties are auto-detected by local name
(hasSymptom, hasShape*, hasColor/hasColour) and by rdfs:subPropertyOf.

Disease definitions are read from owl:equivalentClass *and* rdfs:subClassOf
axioms by a recursive walker over OWL class expressions:

    TomatoDCO   EarlyBlight ≡ TomatoFungalDisease and hasColor some (Black or Brown or Yellow)
                              and hasShape some LeafOutline_EarlyBlight
                              and hasSymptom some EarlyBlightSpotsOnLeaf
    RiceDO      RiceBrownSpotFungalDisease ⊑ abnormalityGroup some
                              (SpotOnLeaf and hasColor some (Brown and DarkBrown and Gray)
                               and hasShape some (Circular and Oval) and hasGrowthStage some Tillering)

Every anonymous filler of a non-feature property (abnormalityGroup in RiceDO) is
read as an *expectation group*: the features that the ontology says occur
together. The flat expectation of a disease (used by SHACL and the assessment) is
the union over its groups; the groups are kept for group-level checks and the KG.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

import rdflib
from rdflib import OWL, RDF, RDFS
from rdflib.collection import Collection

FEATURES = ("hasSymptom", "hasShape", "hasColor")   # canonical feature kinds
PROPERTIES = FEATURES                                # backward-compatible name
ROLES = ("decisive", "informative")
# decisive kinds decide the outcome (own vs another class's feature);
# informative kinds are only reported (Info) and scored separately.
DEFAULT_ROLE = {"hasSymptom": "decisive", "hasShape": "decisive", "hasColor": "informative"}
_LABEL = {"hasSymptom": "Symptom", "hasShape": "Shape", "hasColor": "Color"}
_WORD = {"hasSymptom": "symptom", "hasShape": "shape", "hasColor": "colour"}


def kind_label(kind: str) -> str:
    """CamelCase label of a feature kind, used in check names (OtherSymptom, OtherBorder)."""
    if kind in _LABEL:
        return _LABEL[kind]
    k = kind[3:] if kind.startswith("has") and len(kind) > 3 and kind[3].isupper() else kind
    return k[:1].upper() + k[1:]


def kind_word(kind: str) -> str:
    """Plain word for a feature kind, used in messages (symptom, colour, border)."""
    if kind in _WORD:
        return _WORD[kind]
    lab = kind_label(kind)
    return re.sub(r"(?<!^)(?=[A-Z])", " ", lab).lower()
SKOS = rdflib.Namespace("http://www.w3.org/2004/02/skos/core#")

AUTO_PATTERNS = {  # local-name patterns for auto-detection (case-insensitive)
    "hasSymptom": r"^hasSymptom$",
    "hasShape": r"^hasShape",
    "hasColor": r"^hasColou?r$",
}


def local(iri) -> str:
    s = str(iri)
    return s.rsplit("#", 1)[-1].rsplit("/", 1)[-1]


# ---------------------------------------------------------------------------
# Ontology binding
# ---------------------------------------------------------------------------
@dataclass
class OntologyBinding:
    """How to read one ontology. Every field is optional."""
    name: str | None = None                       # label used in messages, e.g. "RiceDO"
    features: dict[str, dict] = field(default_factory=dict)
    #   kind -> {"properties": [local names or IRIs], "roots": [class names],
    #            "role": decisive | informative, "families": [family names in the TCAV table]}
    #   Kinds other than hasSymptom / hasShape / hasColor may be added (e.g. hasBorder);
    #   they need properties or roots, since they cannot be detected by name.
    group_properties: list[str] | None = None     # None = any property with an anonymous filler
    disease_root: str | list[str] | None = None   # only subclasses of this class (first found) are diseases
    axioms: tuple[str, ...] = ("equivalentClass", "subClassOf")
    conjunction_in_filler: str = "or"             # 'Brown and DarkBrown' inside hasColor is read as
                                                  # alternatives; only 'or' is supported (recorded and reported)
    min_groups_for_group_check: int = 2           # group SHACL checks only when a disease has >= n groups
    use_features: list[str] | None = None         # e.g. [hasSymptom, hasColor]; None = all three
    strip_prefixes: list[str] = field(default_factory=lambda: ["color", "colour", "shape", "texture", "lesion"])

    @classmethod
    def load(cls, path: str | None) -> "OntologyBinding":
        if not path:
            return cls()
        import yaml
        with open(path) as f:
            raw = yaml.safe_load(f) or {}
        if "axioms" in raw:
            raw["axioms"] = tuple(raw["axioms"])
        b = cls(**raw)
        if b.conjunction_in_filler != "or":
            raise ValueError("binding: conjunction_in_filler must be 'or' (conjunctions inside a "
                             "feature filler are read as alternatives); 'and' is not supported")
        return b


@dataclass
class DiseaseDefinition:
    iri: rdflib.URIRef
    name: str
    parent: str | None = None
    # feature kind -> filler class IRIs, expanded with subclasses
    expected: dict[str, set[rdflib.URIRef]] = field(default_factory=dict)
    # fillers as written in the ontology (before subclass expansion)
    asserted: dict[str, set[rdflib.URIRef]] = field(default_factory=dict)
    # expectation groups: each is {kind: asserted fillers} plus the axiom it came from
    groups: list[dict] = field(default_factory=list)


# backward-compatible aliases
OntologyProfile = OntologyBinding


class Ontology:
    def __init__(self, path: str, binding: OntologyBinding | str | None = None):
        self.path = path
        self.binding = binding if isinstance(binding, OntologyBinding) else OntologyBinding.load(binding)
        self.g = rdflib.Graph()
        self.g.parse(path)
        self.ns = self._namespace()
        self.name = self.binding.name or self._ontology_label()
        extra = [k for k in self.binding.features if k not in FEATURES]
        self.kinds: tuple[str, ...] = FEATURES + tuple(extra)
        for k in self.kinds:
            r = self.role(k)
            if r not in ROLES:
                raise ValueError(f"binding: role of {k} must be one of {ROLES}, not {r!r}")
        self.feature_props: dict[rdflib.URIRef, str] = self._feature_properties()
        self.feature_roots: dict[str, set[rdflib.URIRef]] = self._feature_roots()
        self._concepts = None
        self.notes: list[str] = []
        self.diseases: dict[str, DiseaseDefinition] = self._read_definitions()

    # ------------------------------------------------------------- feature kinds
    def role(self, kind: str) -> str:
        cfg = self.binding.features.get(kind) or {}
        return cfg.get("role") or DEFAULT_ROLE.get(kind, "decisive")

    @property
    def decisive_kinds(self) -> list[str]:
        return [k for k in self.kinds if self.role(k) == "decisive"]

    @property
    def informative_kinds(self) -> list[str]:
        return [k for k in self.kinds if self.role(k) == "informative"]

    def kind_for_family(self, family) -> str | None:
        """Feature kind for a family name of the TCAV table (color, shape, texture,
        or a name listed under 'families' in the binding, or the kind's own word)."""
        f = str(family or "").strip().lower()
        if not f:
            return None
        for k in self.kinds:
            fams = [str(x).lower() for x in (self.binding.features.get(k) or {}).get("families", []) or []]
            if f in fams:
                return k
        canon = {"color": "hasColor", "colour": "hasColor", "shape": "hasShape",
                 "texture": "hasSymptom", "symptom": "hasSymptom", "lesion": "hasSymptom"}
        if f in canon:
            return canon[f]
        for k in self.kinds:
            if f in (k.lower(), kind_label(k).lower(), kind_word(k).replace(" ", "")):
                return k
        return None

    # ------------------------------------------------------------------ helpers
    def _namespace(self) -> str:
        counts: dict[str, int] = {}
        for c in self.g.subjects(RDF.type, OWL.Class):
            if isinstance(c, rdflib.URIRef):
                s = str(c)
                ns = s.rsplit("#", 1)[0] + "#" if "#" in s else s.rsplit("/", 1)[0] + "/"
                counts[ns] = counts.get(ns, 0) + 1
        if not counts:
            raise ValueError("No named OWL classes found in ontology")
        return max(counts, key=counts.get)

    def _ontology_label(self) -> str:
        for o in self.g.subjects(RDF.type, OWL.Ontology):
            lab = self.g.value(o, RDFS.label)
            if lab:
                return str(lab)
        return os.path.splitext(os.path.basename(self.path))[0]

    def iri(self, name: str) -> rdflib.URIRef:
        """IRI for a class given by full IRI, local name or label.

        The ontology's own namespace is tried first; ontologies whose classes live in
        another namespace (e.g. OBO IRIs in RiceDO) are matched by local name or label."""
        if name.startswith("http"):
            return rdflib.URIRef(name)
        guess = rdflib.URIRef(self.ns + name)
        if (guess, None, None) in self.g:
            return guess
        if not hasattr(self, "_name_index"):
            idx = {}
            for c in set(self.g.subjects(RDF.type, OWL.Class)):
                if isinstance(c, rdflib.URIRef):
                    idx.setdefault(local(c), c)
                    for lab in self.g.objects(c, RDFS.label):
                        idx.setdefault(str(lab), c)
            self._name_index = idx
        return self._name_index.get(name, guess)

    def label(self, iri) -> str:
        lab = self.g.value(iri, RDFS.label) or self.g.value(iri, SKOS.prefLabel)
        return str(lab) if lab else local(iri)

    def subclasses(self, cls: rdflib.URIRef) -> set[rdflib.URIRef]:
        """cls plus all its named (transitive) subclasses."""
        out = {cls}
        frontier = [cls]
        while frontier:
            c = frontier.pop()
            for sub in self.g.subjects(RDFS.subClassOf, c):
                if isinstance(sub, rdflib.URIRef) and sub not in out:
                    out.add(sub)
                    frontier.append(sub)
        return out

    def superclasses(self, cls: rdflib.URIRef) -> set[rdflib.URIRef]:
        out = {cls}
        frontier = [cls]
        while frontier:
            c = frontier.pop()
            for sup in self.g.objects(c, RDFS.subClassOf):
                if isinstance(sup, rdflib.URIRef) and sup not in out:
                    out.add(sup)
                    frontier.append(sup)
        return out

    def _by_local(self, name: str, kind=OWL.ObjectProperty):
        if name.startswith("http"):
            return rdflib.URIRef(name)
        for s in self.g.subjects(RDF.type, kind):
            if isinstance(s, rdflib.URIRef) and local(s) == name:
                return s
        return None

    # ------------------------------------------------- step 1: feature properties
    def _feature_properties(self) -> dict[rdflib.URIRef, str]:
        """property IRI -> feature kind, from the binding or by auto-detection."""
        props: dict[rdflib.URIRef, str] = {}
        configured = {k: v.get("properties") for k, v in self.binding.features.items() if v.get("properties")}
        all_props = [p for p in self.g.subjects(RDF.type, OWL.ObjectProperty) if isinstance(p, rdflib.URIRef)]
        used = self.binding.use_features or self.kinds
        for kind in self.kinds:
            if kind not in used:          # switched off: its properties are not read at all
                continue
            if kind in configured:
                for n in configured[kind]:
                    p = self._by_local(n)
                    if p is None:
                        raise ValueError(f"binding: property {n!r} not found in {self.path}")
                    props[p] = kind
            elif kind in AUTO_PATTERNS:   # other kinds need properties or roots in the binding
                for p in all_props:
                    if re.search(AUTO_PATTERNS[kind], local(p), re.I):
                        props.setdefault(p, kind)
        # sub-properties inherit the kind of their super-property
        changed = True
        while changed:
            changed = False
            for sub, sup in self.g.subject_objects(RDFS.subPropertyOf):
                if sup in props and sub not in props and isinstance(sub, rdflib.URIRef):
                    props[sub] = props[sup]
                    changed = True
        return props

    def _feature_roots(self) -> dict[str, set[rdflib.URIRef]]:
        """kind -> root classes whose subclasses are concepts of that kind
        (rdfs:range of the feature properties + roots from the binding)."""
        roots: dict[str, set] = {k: set() for k in self.kinds}
        used = self.binding.use_features or self.kinds
        for p, kind in self.feature_props.items():
            for r in self.g.objects(p, RDFS.range):
                if isinstance(r, rdflib.URIRef):
                    roots[kind].add(r)
        for kind, cfg in self.binding.features.items():
            if kind not in used:
                continue
            for n in cfg.get("roots", []) or []:
                c = self._by_local(n, OWL.Class)
                if c is not None:          # bindings may list names for several ontology versions
                    roots[kind].add(c)
        return roots

    def kind_of_class(self, cls) -> str | None:
        """Feature kind of a named class by its position in the hierarchy."""
        sup = self.superclasses(cls)
        for kind, rs in self.feature_roots.items():
            if sup & rs:
                return kind
        return None

    # -------------------------------------------- step 2: class-expression walker
    def _named(self, node) -> set[rdflib.URIRef]:
        """Named classes in a filler: a class, a union, or an intersection, whose
        members are read as alternatives (binding: conjunction_in_filler = or)."""
        if isinstance(node, rdflib.URIRef):
            return {node}
        out = set()
        for key in (OWL.unionOf, OWL.intersectionOf):
            lst = self.g.value(node, key)
            if lst is not None:
                for m in Collection(self.g, lst):
                    out |= self._named(m)
        return out

    def _walk(self, node, group: dict, groups: list, parents: list, top: bool):
        """Collect feature fillers of one class expression into `group`;
        anonymous fillers of other properties start new groups."""
        if isinstance(node, rdflib.URIRef):
            kind = self.kind_of_class(node)
            if kind is not None:
                group.setdefault(kind, set()).add(node)     # e.g. SpotOnLeaf inside a group
            elif top:
                parents.append(node)
            return
        inter = self.g.value(node, OWL.intersectionOf)
        if inter is not None:
            for m in Collection(self.g, inter):
                self._walk(m, group, groups, parents, top)
            return
        union = self.g.value(node, OWL.unionOf)
        if union is not None:                              # alternatives at expression level
            for m in Collection(self.g, union):
                self._walk(m, group, groups, parents, False)
            return
        prop = self.g.value(node, OWL.onProperty)
        filler = self.g.value(node, OWL.someValuesFrom)
        if prop is None or filler is None:
            return
        if prop in self.feature_props:
            group.setdefault(self.feature_props[prop], set()).update(self._named(filler))
            return
        gp = self.binding.group_properties
        is_group = (gp is None and not isinstance(filler, rdflib.URIRef)) or \
                   (gp is not None and local(prop) in gp)
        if is_group:
            sub: dict = {}
            self._walk(filler, sub, groups, [], False)
            if sub:
                groups.append(sub)

    def _read_definitions(self) -> dict[str, DiseaseDefinition]:
        names = self.binding.disease_root or []
        names = [names] if isinstance(names, str) else names
        roots = [r for r in (self._by_local(n, OWL.Class) for n in names) if r is not None]
        allowed = self.subclasses(roots[0]) if roots else None
        if names and not roots:
            self.notes.append(f"disease_root {names} not found: all classes considered")
        concept_classes = set()           # a symptom class defined by features is not a disease
        for rs in self.feature_roots.values():
            for r in rs:
                concept_classes |= self.subclasses(r)
        preds = {"equivalentClass": OWL.equivalentClass, "subClassOf": RDFS.subClassOf}
        defs: dict[str, DiseaseDefinition] = {}
        for axiom in self.binding.axioms:
            for cls, expr in self.g.subject_objects(preds[axiom]):
                if not isinstance(cls, rdflib.URIRef) or cls in concept_classes:
                    continue
                if isinstance(expr, rdflib.URIRef):       # plain named superclass
                    continue
                top: dict = {}
                groups: list = []
                parents: list = []
                self._walk(expr, top, groups, parents, True)
                # under the disease root: asserted subclass, or a named superclass inside the
                # definition itself ('D == WheatDisease and ...', as in TomatoDCO-style axioms)
                if allowed is not None and cls not in allowed and not any(p in allowed for p in parents):
                    continue
                if top:                                   # flat definition = one group
                    groups.insert(0, top)
                if not groups:
                    continue
                d = defs.setdefault(local(cls), DiseaseDefinition(iri=cls, name=local(cls)))
                if parents and d.parent is None:
                    d.parent = local(parents[0])
                for grp in groups:
                    d.groups.append({"axiom": axiom, "features": grp})
                    for kind, fillers in grp.items():
                        d.asserted.setdefault(kind, set()).update(fillers)
        generic = set()
        for rs in self.feature_roots.values():
            for r in rs:
                generic |= self.superclasses(r)
        for d in defs.values():
            for kind in list(d.asserted):
                too_wide = d.asserted[kind] & generic
                if too_wide:   # e.g. 'hasSymptom some Abnormality' would allow every concept
                    self.notes.append(f"{d.name}: generic {kind} filler(s) "
                                      f"{', '.join(sorted(local(x) for x in too_wide))} ignored")
                    d.asserted[kind] -= too_wide
                    for grp in d.groups:
                        grp["features"].get(kind, set()).difference_update(too_wide)
                if not d.asserted[kind]:
                    del d.asserted[kind]
            if d.parent is None:
                sup = [o for o in self.g.objects(d.iri, RDFS.subClassOf) if isinstance(o, rdflib.URIRef)]
                d.parent = local(sup[0]) if sup else None
            for kind, fillers in d.asserted.items():
                exp = set()
                for f in fillers:
                    exp |= self.subclasses(f)
                d.expected[kind] = exp
        return {n: d for n, d in defs.items() if d.asserted}

    # ----------------------------------------------------------- vocabularies
    def all_concepts(self) -> dict[str, set[rdflib.URIRef]]:
        """Every concept class of each feature kind: subclasses of the roots,
        plus every filler used in a disease definition."""
        if self._concepts is None:
            out = {k: set() for k in self.kinds}
            for kind, roots in self.feature_roots.items():
                for r in roots:
                    out[kind] |= self.subclasses(r)
            for d in self.diseases.values():
                for kind, fillers in d.asserted.items():
                    for f in fillers:
                        out[kind] |= self.subclasses(f)
            # a class reachable from several roots keeps the first kind (symptom > shape > colour > others)
            seen: set = set()
            for kind in self.kinds:
                out[kind] -= seen
                seen |= out[kind]
            self._concepts = out
        return self._concepts

    def family_of(self, iri) -> str:
        if iri is None:
            return "other"
        for kind, classes in self.all_concepts().items():
            if iri in classes:
                return kind
        return "other"

    def terms(self) -> dict[str, rdflib.URIRef]:
        """Candidate targets for concept mapping: local name -> IRI."""
        out = {}
        for classes in self.all_concepts().values():
            for c in classes:
                out[local(c)] = c
        return out

    def labels(self, iri) -> list[str]:
        out = [local(iri)]
        for p in (RDFS.label, SKOS.prefLabel, SKOS.altLabel):
            out += [str(o) for o in self.g.objects(iri, p)]
        return out

    @property
    def prefix(self) -> str:
        """Turtle prefix for the ontology's own namespace, from the binding name
        (TomatoDCO -> tomatodco:, RiceDO -> ricedo:). Only notation: IRIs are unchanged."""
        return re.sub(r"[^a-z0-9]", "", self.name.lower()) or "dom"

    @property
    def profile(self):          # backward-compatible alias
        return self.binding

    def profile_report(self):   # backward-compatible alias
        return self.binding_report()

    # ---------------------------------------------------------------- report
    def binding_report(self) -> list[str]:
        """What the tool read from the ontology (printed and saved per run)."""
        lines = [f"Ontology: {self.name} ({self.path}), namespace {self.ns}"]
        for kind in self.kinds:
            ps = sorted(local(p) for p, k in self.feature_props.items() if k == kind)
            rs = sorted(local(r) for r in self.feature_roots[kind])
            if not (ps or rs or self.all_concepts()[kind]) and len(self.kinds) > 3:
                continue          # a plant kind that this ontology does not use
            lines.append(f"  {kind} ({self.role(kind)}): properties {ps or '-'}; roots {rs or '-'}; "
                         f"{len(self.all_concepts()[kind])} concept classes")
        n_eq = sum(any(g['axiom'] == 'equivalentClass' for g in d.groups) for d in self.diseases.values())
        lines.append(f"  {len(self.diseases)} diseases with expectations "
                     f"({n_eq} from equivalentClass, {len(self.diseases) - n_eq} from subClassOf only); "
                     f"{sum(len(d.groups) for d in self.diseases.values())} expectation groups")
        return lines

    def discriminative_report(self) -> list[str]:
        """Plain-language notes on how well each feature kind can separate diseases."""
        notes = []
        n = len(self.diseases)
        for p in self.kinds:
            sets = [frozenset(d.asserted.get(p, ())) for d in self.diseases.values()]
            if not any(sets) and len(self.kinds) > 3 and not self.all_concepts()[p]:
                continue          # a plant kind that this ontology does not use
            if not any(sets):
                notes.append(f"{p}: no disease uses this feature.")
                continue
            counts: dict[str, int] = {}
            for s in sets:
                for c in s:
                    counts[local(c)] = counts.get(local(c), 0) + 1
            shared = sorted((k for k, v in counts.items() if v > 1), key=lambda k: -counts[k])
            missing = sum(1 for s in sets if not s)
            if len(set(sets)) == 1:
                notes.append(f"{p}: all {n} diseases share the same filler "
                             f"({', '.join(sorted(local(c) for c in sets[0]))}) "
                             f"-> this property cannot discriminate diseases.")
            elif shared:
                top = ", ".join(f"{k} ({counts[k]}/{n})" for k in shared[:5])
                notes.append(f"{p}: fillers shared across diseases: {top}.")
            else:
                notes.append(f"{p}: every disease has its own filler -> fully discriminative.")
            if missing:
                notes.append(f"{p}: {missing}/{n} diseases have no {p} expectation (not checked for them).")
        disjoint = list(self.g.triples((None, OWL.disjointWith, None)))
        if not disjoint and not list(self.g.subjects(RDF.type, OWL.AllDisjointClasses)):
            notes.append("No disjointness axioms: an OWL reasoner (open world) cannot derive "
                         "contradictions, so closed-world SHACL validation is used.")
        notes += sorted(set(self.notes))
        if self.binding.conjunction_in_filler == "or":
            notes.append("Conjunctions inside a feature filler (e.g. hasColor some (Brown and Gray)) "
                         "are read as alternatives (binding: conjunction_in_filler = or).")
        return notes
