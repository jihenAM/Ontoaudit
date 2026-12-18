"""Assemble one queryable knowledge graph:

  class-level explanations (RDF)      from to_rdf.py
+ expectation triples                  derived here from the OWL disease definitions
                                       (flat oa:expectsSymptom/Shape/Color or oa:expects<Kind> links, plus one
                                       oa:ExpectationGroup per group / axiom)
+ concept mappings                     oa:ConceptMapping per TCAV concept / class name, with
                                       method and score (how the link to the ontology was made)
+ ontology binding                     which properties and roots were read for each feature kind
+ SHACL validation results             from validate.py
+ per-explanation assessments             outcome / alignment from summary.csv
+ provenance (PROV-O)                  model, TCAV run, ontology, audit run;
                                       one oa:Layer per model layer and one oa:CAV per
                                       (model, layer, concept), linked to the concept image set
+ image provenance (optional)          oa:ConceptImage -> oa:SourceImage -> near-duplicate
                                       group -> data split; the model is derived from the
                                       training split, so a concept cut from training images
                                       or from TCAV target images is flagged
+ optional per-class performance       recall / support from a confusion matrix
+ the ontology itself                  so SPARQL can use its class hierarchy
"""
from __future__ import annotations

import os
from collections import defaultdict
from datetime import datetime, timezone

import pandas as pd
import rdflib
from rdflib import Literal, RDF, RDFS, XSD, OWL

from .ontology import Ontology, kind_label, local
from .to_rdf import EX, OA, PROV, norm

PROPS = {"hasSymptom": OA.expectsSymptom, "hasShape": OA.expectsShape, "hasColor": OA.expectsColor}


def expects_property(kind: str) -> rdflib.URIRef:
    """oa:expectsSymptom / Shape / Color, or oa:expects<Kind> for kinds a binding adds."""
    return PROPS.get(kind) or OA["expects" + kind_label(kind)]


def expectations(onto: Ontology, groups: bool = True) -> rdflib.Graph:
    """Flatten 'D ≡ ... hasSymptom some S' (or D ⊑ abnormalityGroup some (S and ...))
    into 'D oa:expectsSymptom S' so that SPARQL can join explanations with what
    the ontology expects. With groups=True, also one oa:ExpectationGroup node per
    group, keeping which features the ontology says occur together."""
    g = rdflib.Graph()
    for d in onto.diseases.values():
        g.add((d.iri, RDF.type, OA.VerifiableDisease))
        for p, fillers in d.expected.items():
            for f in fillers:
                g.add((d.iri, expects_property(p), f))
                g.add((d.iri, OA.expectsConcept, f))
        if not groups or len(d.groups) < 2:      # a single flat definition adds nothing new
            continue
        for i, grp in enumerate(d.groups, 1):
            node = EX[f"expectation_{d.name}_g{i}"]
            g.add((node, RDF.type, OA.ExpectationGroup))
            g.add((node, OA.forDisease, d.iri))
            g.add((node, OA.fromAxiom, Literal(grp["axiom"])))
            for p, fillers in grp["features"].items():
                for f in fillers:
                    g.add((node, expects_property(p), f))
    for p, classes in onto.all_concepts().items():
        for c in classes:
            g.add((c, OA.conceptFamily, Literal(p)))
    # the role of each feature kind, so that queries need not name the kinds:
    # '?d ?ep ?c . ?ep oa:featureRole oa:Decisive' = a decisive feature D expects
    for k in onto.kinds:
        if any(k in d.expected for d in onto.diseases.values()):
            role = OA.Decisive if onto.role(k) == "decisive" else OA.Informative
            g.add((expects_property(k), OA.featureRole, role))
    return g


def mappings_graph(rows: list[dict], onto: Ontology) -> rdflib.Graph:
    """One oa:ConceptMapping per name in the TCAV table (concept or class)."""
    g = rdflib.Graph()
    act = EX["run_mapping"]
    g.add((act, RDF.type, PROV.Activity))
    g.add((act, RDF.type, OA.MappingRun))
    g.add((act, PROV.used, EX["ontology"]))
    for r in rows:
        m = EX[f"mapping_{r['kind']}_{norm(r['name'])}"]
        g.add((m, RDF.type, OA.ConceptMapping))
        g.add((m, OA.sourceName, Literal(str(r["name"]))))
        g.add((m, OA.nameKind, Literal(r["kind"])))
        if r["iri"] != "none":
            g.add((m, OA.mappedTo, onto.iri(r["iri"])))
        else:
            g.add((m, OA.mappedTo, OA.NoDomainMatch))
        g.add((m, OA.mappingMethod, Literal(r["method"])))
        g.add((m, OA.mappingScore, Literal(float(r["score"]), datatype=XSD.decimal)))
        g.add((m, OA.needsReview, Literal(r["review"] == "yes")))
        g.add((m, PROV.wasGeneratedBy, act))
    return g


def binding_graph(onto: Ontology) -> rdflib.Graph:
    """Which ontology properties / roots were read as which feature kind."""
    g = rdflib.Graph()
    ent = EX["ontology"]
    g.add((ent, OA.bindingName, Literal(onto.name)))
    for p, kind in sorted(onto.feature_props.items()):
        node = EX[f"featureBinding_{local(p)}"]
        g.add((ent, OA.featureBinding, node))
        g.add((node, OA.featureKind, Literal(kind)))
        g.add((node, OA.property, p))
    for kind, roots in onto.feature_roots.items():
        for r in roots:
            g.add((EX[f"featureRoot_{local(r)}"], OA.featureKind, Literal(kind)))
            g.add((EX[f"featureRoot_{local(r)}"], OA.rootClass, r))
            g.add((ent, OA.featureRoot, EX[f"featureRoot_{local(r)}"]))
    return g


def _stem(path) -> str:
    return os.path.splitext(os.path.basename(str(path)))[0]


def layers_graph(data: rdflib.Graph, tcav_run) -> rdflib.Graph:
    """One oa:Layer per (model, layer name) and one oa:CAV per (model, layer, concept).
    Each concept response points to the CAV it was computed with; each CAV to its layer
    and, if concept provenance was loaded, to the concept image set it was learned from."""
    g = rdflib.Graph()
    for e in data.subjects(RDF.type, OA.ClassExplanation):
        model = data.value(e, OA.model)
        name = str(data.value(e, OA.bottleneck))
        mkey = local(model).removeprefix("model_")
        layer = EX[f"layer_{mkey}_{norm(name)}"]
        g.add((layer, RDF.type, OA.Layer))
        g.add((layer, RDF.type, PROV.Entity))
        g.add((layer, RDFS.label, Literal(name)))
        g.add((layer, OA.layerName, Literal(name)))
        g.add((layer, OA.layerOf, model))
        g.add((e, OA.atLayer, layer))
        g.add((tcav_run, PROV.used, layer))
        for r in data.objects(e, OA.hasConceptResponse):
            label = str(data.value(r, OA.conceptLabel))
            cav = EX[f"cav_{mkey}_{norm(name)}_{norm(label)}"]
            g.add((cav, RDF.type, OA.CAV))
            g.add((cav, RDF.type, PROV.Entity))
            g.add((cav, OA.atLayer, layer))
            g.add((cav, PROV.wasGeneratedBy, tcav_run))
            cs = data.value(r, OA.conceptImageSet)
            if cs is not None:
                g.add((cav, PROV.wasDerivedFrom, cs))
            g.add((r, OA.usedCAV, cav))
    return g


def image_provenance_graph(images: pd.DataFrame, split: pd.DataFrame | None, models,
                           target_split: str = "test", train_split: str = "train") -> rdflib.Graph:
    """Image-level provenance of the concept images.

    images: one row per concept image (provenance.csv of make_rice_concepts.py):
            concept, file, source_image[, source_class, bbox, method]
    split:  one row per dataset image (split.csv of split_rice.py):
            source_path, class, split, group
    Every concept image is derived from a source image; a source image belongs to a
    near-duplicate group, and a group to one split. The model was derived from the
    training split and TCAV was computed on target_split, so for each concept image set
    the graph states whether its sources overlap either of them.
    """
    g = rdflib.Graph()
    info = {}
    if split is not None:
        for _, r in split.iterrows():
            info[os.path.basename(str(r["source_path"]))] = (str(r["split"]), str(r["group"]), str(r.get("class", "")))
        for sp in sorted({v[0] for v in info.values()}):
            s = EX["split_" + norm(sp)]
            g.add((s, RDF.type, OA.DataSplit))
            g.add((s, RDF.type, PROV.Entity))
            g.add((s, RDFS.label, Literal(sp)))
        for sp, grp, _ in set(info.values()):
            gi = EX["group_" + norm(grp)]
            g.add((gi, RDF.type, OA.NearDuplicateGroup))
            g.add((gi, OA.inSplit, EX["split_" + norm(sp)]))
        for m in models:
            g.add((m, PROV.wasDerivedFrom, EX["split_" + norm(train_split)]))

    sources = defaultdict(set)  # concept -> splits of its source images
    for _, r in images.iterrows():
        concept = str(r["concept"])
        cs = EX["conceptset_" + norm(concept)]
        g.add((cs, RDF.type, OA.ConceptImageSet))
        g.add((cs, RDF.type, PROV.Collection))
        g.add((cs, RDFS.label, Literal(concept)))
        ci = EX[f"conceptimage_{norm(concept)}_{norm(_stem(r['file']))}"]
        src_name = os.path.basename(str(r["source_image"]))
        src = EX["image_" + norm(_stem(src_name))]
        g.add((ci, RDF.type, OA.ConceptImage))
        g.add((ci, RDF.type, PROV.Entity))
        g.add((ci, OA.fileName, Literal(str(r["file"]))))
        g.add((ci, PROV.wasDerivedFrom, src))
        g.add((cs, PROV.hadMember, ci))
        for col, prop in (("bbox", OA.bbox), ("method", OA.generationMethod)):
            if col in r and str(r[col]) not in ("", "nan"):
                g.add((ci, prop, Literal(str(r[col]))))
        g.add((src, RDF.type, OA.SourceImage))
        g.add((src, RDF.type, PROV.Entity))
        g.add((src, OA.fileName, Literal(src_name)))
        if "source_class" in r and str(r["source_class"]) not in ("", "nan"):
            g.add((src, OA.classLabel, Literal(str(r["source_class"]))))
        if src_name in info:
            sp, grp, _ = info[src_name]
            g.add((src, OA.inGroup, EX["group_" + norm(grp)]))
            sources[concept].add(sp)
        else:
            sources[concept].add("unknown")

    for concept, sps in sources.items():
        cs = EX["conceptset_" + norm(concept)]
        for sp in sorted(sps):
            g.add((cs, OA.sourceSplit, Literal(sp)))
        if split is not None:
            g.add((cs, OA.sourcesInTrainingSplit, Literal(train_split in sps)))
            g.add((cs, OA.sourcesInTCAVTargets, Literal(target_split in sps)))
    return g


def build_kg(data: rdflib.Graph, report: rdflib.Graph, summary: pd.DataFrame, onto: Ontology,
             meta: dict, recall: dict | None = None, mapping_rows: list[dict] | None = None,
             images: pd.DataFrame | None = None, split: pd.DataFrame | None = None) -> rdflib.Graph:
    kg = rdflib.Graph()
    for prefix, ns in data.namespaces():
        kg.bind(prefix, ns)
    kg.bind("owl", OWL)
    kg += data
    kg += expectations(onto)
    kg += report
    kg += onto.g

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    onto_ent = EX["ontology"]
    kg.add((onto_ent, RDF.type, PROV.Entity))
    kg.add((onto_ent, RDFS.label, Literal(meta.get("ontology_label", onto.path.rsplit("/", 1)[-1]))))
    kg.add((onto_ent, OA.ontologyIRI, rdflib.URIRef(onto.ns.rstrip("#/"))))
    kg += binding_graph(onto)
    if mapping_rows:
        kg += mappings_graph(mapping_rows, onto)

    tcav_run = EX["run_tcav"]
    kg.add((tcav_run, RDF.type, PROV.Activity))
    kg.add((tcav_run, RDF.type, OA.TCAVRun))
    for k in ("num_random_runs", "tcav_alpha_linear"):
        if k in meta:
            kg.add((tcav_run, OA[k], Literal(meta[k])))
    audit_run = EX["run_audit"]
    kg.add((audit_run, RDF.type, PROV.Activity))
    kg.add((audit_run, RDF.type, OA.AuditRun))
    kg.add((audit_run, PROV.used, onto_ent))
    kg.add((audit_run, PROV.endedAtTime, Literal(now, datatype=XSD.dateTime)))
    kg.add((audit_run, OA.significanceRule, Literal(meta.get("significance_rule", ""))))
    kg.add((audit_run, OA.tool, Literal("ontoaudit")))

    for m in set(data.objects(None, OA.model)):
        kg.add((m, RDF.type, PROV.Entity))
        kg.add((m, RDF.type, OA.Model))
        kg.add((tcav_run, PROV.used, m))
        for k in ("architecture", "dataset", "training_strategy"):
            if meta.get(k):
                kg.add((m, OA[k], Literal(meta[k])))

    for e in data.subjects(RDF.type, OA.ClassExplanation):
        kg.add((e, PROV.wasGeneratedBy, tcav_run))
    if images is not None:
        kg += image_provenance_graph(images, split, set(data.objects(None, OA.model)),
                                     meta.get("tcav_target_split", "test"), meta.get("train_split", "train"))
        known = {str(c) for c in images["concept"]}
        for r in list(kg.subjects(RDF.type, OA.ConceptResponse)):
            label = str(kg.value(r, OA.conceptLabel))
            if label in known:
                kg.add((r, OA.conceptImageSet, EX["conceptset_" + norm(label)]))
    kg += layers_graph(kg, tcav_run)

    for _, r in summary.iterrows():
        key = f"{norm(r['model'])}_{norm(r['class'])}_{norm(r['layer'])}"
        e = EX["explanation_" + key]
        v = EX["assessment_" + key]
        kg.add((v, RDF.type, OA.Assessment))
        kg.add((v, OA.about, e))
        kg.add((v, PROV.wasGeneratedBy, audit_run))
        kg.add((v, OA.outcome, Literal(r["outcome"])))
        for col, prop in (("alignment", OA.alignment), ("colour_alignment", OA.colourAlignment)):
            if pd.notna(r.get(col)):
                kg.add((v, prop, Literal(float(r[col]), datatype=XSD.decimal)))
        # own feature used, per decisive kind: oa:sensitiveToOwnSymptom / Shape, or
        # oa:sensitiveToOwn<Kind> for kinds a binding adds (e.g. sensitiveToOwnBorder)
        for k in onto.decisive_kinds:
            lab = kind_label(k)
            col = f"sensitive_to_own_{lab.lower()}"
            if pd.notna(r.get(col)):
                kg.add((v, OA["sensitiveToOwn" + lab], Literal(str(r[col]) == "True")))
        if pd.notna(r.get("complete_group_matched")):
            kg.add((v, OA.completeGroupMatched, Literal(str(r["complete_group_matched"]) == "True")))

    if recall:
        for (model_label, cls_iri), (rec, support) in recall.items():
            p = EX[f"perf_{norm(model_label)}_{norm(local(cls_iri))}"]
            kg.add((p, RDF.type, OA.ClassPerformance))
            kg.add((p, OA.model, EX["model_" + norm(model_label)]))
            kg.add((p, OA.forClass, cls_iri))
            kg.add((p, OA.recall, Literal(round(float(rec), 4), datatype=XSD.decimal)))
            kg.add((p, OA.support, Literal(int(support))))
    return kg



def name_shared_lists(g: rdflib.Graph) -> None:
    """Give an IRI to blank nodes that several triples point to (shared SHACL
    property shapes and sequence paths copied from the validation report).
    Turtle writers may inline such nodes and their lists at every use, so the
    file would hold extra triples on reload. The number of triples does not change."""
    import hashlib
    from collections import Counter
    from rdflib import BNode
    refs = Counter(o for o in g.objects() if isinstance(o, BNode))
    shared = [b for b, n in refs.items() if n > 1]
    def sig(b):
        return hashlib.sha1(" ".join(sorted(f"{p} {o}" for p, o in g.predicate_objects(b)
                                            if not isinstance(o, BNode))).encode()).hexdigest()[:10]
    names = {}
    for b in shared:
        base = f"shape_{sig(b)}"; n = base; k = 1
        while n in names.values():
            k += 1; n = f"{base}_{k}"
        names[b] = n
    for b, n in names.items():
        iri = EX[n]
        for s_, p_ in list(g.subject_predicates(b)):
            g.remove((s_, p_, b)); g.add((s_, p_, iri))
        for p_, o_ in list(g.predicate_objects(b)):
            g.remove((b, p_, o_)); g.add((iri, p_, o_))
