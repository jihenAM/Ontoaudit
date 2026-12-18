"""Derive SHACL shapes from the disease expectations read by ontology.py.

Works for any ontology the Ontology class can read (TomatoDCO, RiceDO, ...):
messages name the ontology from the binding, and expectations may come from
equivalentClass or subClassOf axioms.

Feature kinds have a role (binding). Decisive kinds (by default symptom and shape) get
the Incomplete<Kind> and Other<Kind> checks; informative kinds (by default colour) get
Unexpected<Kind>. Other kinds a binding adds (e.g. hasBorder) are checked the same way,
named after the kind (OtherBorder). With the default roles:

For each disease D with expected symptoms S_D, shapes H_D and colours C_D:
  * oa:IncompleteSymptom / IncompleteShape (sh:Warning) positive sensitivity to none of D's own
  * oa:OtherSymptom / OtherShape (sh:Violation) positive sensitivity to one defined for another disease
  * oa:UnexpectedColor (sh:Info)   positive sensitivity to a colour not listed for D (secondary:
                                   TomatoDCO lists abnormal colours only)
  * oa:NoDomainMatch (sh:Info)     positive sensitivity to a concept with no ontology match
  * oa:Uninformative (sh:Info)     no concept is significant at all
  * oa:UncheckedFeature (sh:Info)  positive sensitivity to a symptom / shape / colour concept
                                   while the ontology defines no expectation of that kind for D
                                   (e.g. RiceDO gives no shape for bacterial blight): reported,
                                   because the absence of a check is itself a finding
  * oa:UndefinedFeature (sh:Info) positive sensitivity to a symptom / shape class that the
                                   ontology contains but that no disease definition uses
                                   (e.g. Discoloration in RiceDO v1.2): neither own nor foreign,
                                   so it would otherwise go unreported
  * oa:NoCompleteGroup (sh:Info)   only for ontologies with expectation groups (RiceDO's
                                   abnormalityGroup): the explanation is not positive for every
                                   feature of at least one group (e.g. SpotOnLeaf + Brown + Oval).
                                   Built only when D has >= binding.min_groups_for_group_check groups.
Class-level explanations are selected with a SPARQL target on oa:targetClass,
so shapes need pySHACL's advanced mode.
"""
from __future__ import annotations

import rdflib
from rdflib import BNode, Literal, Namespace, RDF
from rdflib.collection import Collection

from .ontology import Ontology, kind_label, kind_word, local
from .to_rdf import OA

SH = Namespace("http://www.w3.org/ns/shacl#")


def _list(g, items):
    head = BNode()
    Collection(g, head, sorted(items, key=str))
    return head


def build_shapes(onto: Ontology) -> rdflib.Graph:
    g = rdflib.Graph()
    g.bind("sh", SH); g.bind("oa", OA); g.bind(onto.prefix, Namespace(onto.ns)); g.bind("obo", Namespace("http://purl.obolibrary.org/obo/"))
    path = BNode()
    Collection(g, path, [OA.positivelySensitiveTo, OA.testedConcept])

    for name, d in sorted(onto.diseases.items()):
        shape = OA["Shape_" + name]
        g.add((shape, RDF.type, SH.NodeShape))
        tgt = BNode()
        g.add((shape, SH.target, tgt))
        g.add((tgt, RDF.type, SH.SPARQLTarget))
        g.add((tgt, SH.select, Literal(
            f"SELECT ?this WHERE {{ ?this <{OA.targetClass}> <{d.iri}> . }}")))

        def prop(category, severity, message):
            ps = BNode()
            g.add((shape, SH.property, ps))
            g.add((ps, SH.path, path))
            g.add((ps, SH.severity, severity))
            g.add((ps, SH.message, Literal(message)))
            g.add((ps, OA.category, OA[category]))
            return ps

        for p in onto.decisive_kinds:
            label = kind_label(p)
            own = d.expected.get(p, set())
            fillers = {frozenset(x.asserted.get(p, ())) for x in onto.diseases.values()}
            if not own or len(fillers) < 2:   # same filler for every disease: nothing to check
                continue
            everyone = set().union(*(x.expected.get(p, set()) for x in onto.diseases.values()))
            ps = prop("Incomplete" + label, SH.Warning,
                      f"The explanation is positively sensitive to none of the {kind_word(p)}s {onto.name} defines for {name} "
                      f"({', '.join(sorted(local(s) for s in own))}).")
            q = BNode()
            g.add((ps, SH.qualifiedValueShape, q))
            g.add((q, SH["in"], _list(g, own)))
            g.add((ps, SH.qualifiedMinCount, Literal(1)))
            others = everyone - own
            if others:
                ps = prop("Other" + label, SH.Violation,
                          f"The explanation is positively sensitive to a {kind_word(p)} that {onto.name} assigns to another disease, not {name}.")
                n = BNode(); g.add((ps, SH["not"], n)); g.add((n, SH["in"], _list(g, others)))

        for p in onto.decisive_kinds:
            word = kind_word(p)
            if not d.expected.get(p):
                continue                     # UncheckedFeature covers this case
            used = set().union(*(x.expected.get(p, set()) for x in onto.diseases.values()))
            orphan = onto.all_concepts().get(p, set()) - used
            if orphan:
                ps = prop("UndefinedFeature", SH.Info,
                          f"The explanation is positively sensitive to a {word} that {onto.name} contains "
                          f"but defines for no disease.")
                n = BNode(); g.add((ps, SH["not"], n)); g.add((n, SH["in"], _list(g, orphan)))

        for p in onto.informative_kinds:
            own_inf = d.expected.get(p, set())
            if own_inf:
                bad = onto.all_concepts().get(p, set()) - own_inf
                if bad:
                    ps = prop("Unexpected" + kind_label(p), SH.Info,
                              f"The explanation is positively sensitive to a {kind_word(p)} {onto.name} does not list for {name}.")
                    n = BNode(); g.add((ps, SH["not"], n)); g.add((n, SH["in"], _list(g, bad)))

        ps = prop("NoDomainMatch", SH.Info,
                  f"The explanation is positively sensitive to a concept with no {onto.name} counterpart (e.g. a generic texture).")
        n = BNode(); g.add((ps, SH["not"], n)); g.add((n, SH["in"], _list(g, [OA.NoDomainMatch])))

        for kind in onto.kinds:
            word = kind_word(kind)
            pool = onto.all_concepts().get(kind, set())
            if not d.expected.get(kind) and pool:
                ps = prop("UncheckedFeature", SH.Info,
                          f"{onto.name} defines no {word} for {name}: sensitivity to {word} concepts "
                          f"cannot be checked.")
                n = BNode(); g.add((ps, SH["not"], n)); g.add((n, SH["in"], _list(g, pool)))

        _group_check(g, onto, d, shape, path)

        ps = BNode()
        g.add((shape, SH.property, ps))
        g.add((ps, SH.path, OA.positivelySensitiveTo))
        g.add((ps, SH.minCount, Literal(1)))
        g.add((ps, SH.severity, SH.Info))
        g.add((ps, SH.message, Literal("No concept shows positive sensitivity above random.")))
        g.add((ps, OA.category, OA.Uninformative))
    return g


def _group_check(g, onto: Ontology, d, shape, path):
    """sh:or over the disease's groups; each alternative requires a positive
    concept for every feature kind the group lists (sh:and of qualified shapes)."""
    groups = [gr["features"] for gr in d.groups if sum(1 for v in gr["features"].values() if v) >= 2]
    if len(d.groups) < onto.binding.min_groups_for_group_check or not groups:
        return
    alts = []
    seen = set()
    for feats in groups:
        key = frozenset((k, frozenset(v)) for k, v in feats.items() if v)
        if key in seen:
            continue
        seen.add(key)
        parts = []
        for kind, fillers in sorted(feats.items()):
            if not fillers:
                continue
            allowed = set()
            for f in fillers:
                allowed |= onto.subclasses(f)
            ps = BNode()
            g.add((ps, SH.path, path))
            q = BNode(); g.add((ps, SH.qualifiedValueShape, q)); g.add((q, SH["in"], _list(g, allowed)))
            g.add((ps, SH.qualifiedMinCount, Literal(1)))
            node = BNode(); g.add((node, SH.property, ps))
            parts.append(node)
        a = BNode(); g.add((a, SH["and"], _list_keep(g, parts)))
        alts.append(a)
    # a separate node shape with the same target, so that its report rows carry
    # their own severity, message and category
    gs = OA["GroupShape_" + d.name]
    g.add((gs, RDF.type, SH.NodeShape))
    for t in g.objects(shape, SH.target):
        g.add((gs, SH.target, t))
    g.add((gs, SH["or"], _list_keep(g, alts)))
    g.add((gs, SH.severity, SH.Info))
    g.add((gs, OA.category, OA.NoCompleteGroup))
    g.add((gs, SH.message, Literal(
        f"The explanation is not positive for every feature of any one {onto.name} expectation group of {d.name} "
        f"({len(alts)} groups, e.g. lesion type + colour + shape together).")))


def _list_keep(g, items):
    head = BNode()
    Collection(g, head, list(items))
    return head
