"""Run SHACL validation and summarise each explanation."""
from __future__ import annotations

import pandas as pd
import pyshacl
import rdflib
from rdflib import RDF, RDFS

from .ontology import Ontology, kind_label, local
from .shapes import SH
from .to_rdf import OA
from .provenance import basis

SUSPICIOUS = {"OtherSymptom", "OtherShape"}       # with the default roles
INCOMPLETE = {"IncompleteSymptom", "IncompleteShape"}


def suspicious_checks(onto: Ontology, colour_status: bool = False) -> set[str]:
    """Checks that count as another class's evidence: Other<Kind> for every decisive
    kind, plus Unexpected<Kind> for informative kinds if colour_status is set."""
    out = {"Other" + kind_label(k) for k in onto.decisive_kinds}
    if colour_status:
        out |= {"Unexpected" + kind_label(k) for k in onto.informative_kinds}
    return out


def run(data: rdflib.Graph, shapes: rdflib.Graph):
    conforms, report, _ = pyshacl.validate(
        data, shacl_graph=shapes, advanced=True, inference="none", abort_on_first=False)
    # name the check of each result (oa:category), so queries need not parse messages
    category = dict(shapes.subject_objects(OA.category))
    for res in list(report.subjects(RDF.type, SH.ValidationResult)):
        cat = category.get(report.value(res, SH.sourceShape))
        if cat is not None:
            report.add((res, OA.category, cat))
    return conforms, report


def summarise(data: rdflib.Graph, shapes: rdflib.Graph, report: rdflib.Graph,
              onto: Ontology, nonselective_share: float | None = None,
              colour_status: bool = False) -> pd.DataFrame:
    suspicious = suspicious_checks(onto, colour_status)
    decisive, informative = onto.decisive_kinds, onto.informative_kinds
    extra = [k for k in onto.kinds if k not in ("hasSymptom", "hasShape", "hasColor")]
    category = {s: local(c) for s, c in shapes.subject_objects(OA.category)}
    flags: dict = {}
    for res in report.subjects(RDF.type, SH.ValidationResult):
        focus = report.value(res, SH.focusNode)
        cat = category.get(report.value(res, SH.sourceShape), "Other")
        val = report.value(res, SH.value)
        flags.setdefault(focus, {}).setdefault(cat, set())
        if val is not None and not cat.startswith("Incomplete"):
            flags[focus][cat].add(val)

    rows = []
    for e in data.subjects(RDF.type, OA.ClassExplanation):
        target = data.value(e, OA.targetClass)
        dname = local(target)
        d = onto.diseases.get(dname)
        tested = list(data.objects(e, OA.hasConceptResponse))
        positive = list(data.objects(e, OA.positivelySensitiveTo))
        concepts = [data.value(r, OA.testedConcept) for r in positive]
        f = flags.get(e, {})
        labels = lambda cat: "; ".join(sorted(
            str(data.value(r, OA.conceptLabel)) for r in positive
            if data.value(r, OA.testedConcept) in f.get(cat, ())))
        own: dict = {}
        if d is None:
            outcome, align, col_align = "no expectation", None, None
            group_hit = None
        else:
            fam = {}
            for p, cls in onto.all_concepts().items():
                for c in cls:
                    fam[c] = p
            # only decisive kinds the ontology defines for this disease can be judged
            checked = [k for k in decisive if d.expected.get(k)]
            exp_core = set().union(*(d.expected[k] for k in checked)) if checked else set()
            core = [c for c in concepts if fam.get(c) in checked]
            # informative kinds (colour by default) are scored separately
            exp_inf = set().union(*(d.expected.get(k, set()) for k in informative)) if informative else set()
            cols = [c for c in concepts if fam.get(c) in informative]
            align = (sum(c in exp_core for c in core) / len(core)) if core else None
            col_align = (sum(c in exp_inf for c in cols) / len(cols)) if cols else None
            for k in decisive:
                exp_k = d.expected.get(k, set())
                own[k] = any(c in exp_k for c in concepts) if exp_k else None
            group_hit = _complete_group(onto, d, set(concepts))
            if not positive:
                outcome = "uninformative"
            elif nonselective_share and tested and len(positive) / len(tested) >= nonselective_share:
                outcome = "non-selective"
            else:
                # own evidence = the disease's own symptom or own shape is positive on;
                # foreign evidence = another disease's symptom/shape (or colour, if enabled)
                own_used = any(bool(v) for v in own.values())
                foreign = bool(suspicious & f.keys())
                outcome = ("consistent" if own_used and not foreign else
                          "mixed" if own_used else
                          "suspicious" if foreign else "incomplete")
        row = {
            "model": str(data.value(data.value(e, OA.model), RDFS.label)),
            "class": str(data.value(e, OA.classLabel)),
            "layer": str(data.value(e, OA.bottleneck)),
            "outcome": outcome,
            "alignment": None if align is None else round(align, 2),
            "sensitive_to_own_symptom": own.get("hasSymptom"),
            "sensitive_to_own_shape": own.get("hasShape"),
            "colour_alignment": None if col_align is None else round(col_align, 2),
            "complete_group_matched": group_hit,
            "n_tested": len(tested),
            "positive_from_own_class_images": sum(basis(data, e, r) == "own-class images" for r in positive),
            "positive_from_other_class_images": sum(basis(data, e, r) == "other-class images" for r in positive),
            "positive_class_independent": sum(basis(data, e, r) == "class-independent" for r in positive),
            "n_above_random_positive": len(positive),
            "n_below_random": sum(1 for r in tested if data.value(r, OA.evidenceStatus) == OA.BelowRandom),
            "positively_sensitive_to": "; ".join(sorted(str(data.value(r, OA.conceptLabel)) for r in positive)),
            "other_disease_symptoms": labels("OtherSymptom"),
            "other_disease_shapes": labels("OtherShape"),
            "unexpected_colours": labels("UnexpectedColor"),
            "no_domain_match": labels("NoDomainMatch"),
            "unchecked_feature": labels("UncheckedFeature"),
            "undefined_feature": labels("UndefinedFeature"),
        }
        for k in extra:                      # kinds added by the binding (e.g. hasBorder)
            lab = kind_label(k)
            if k in decisive:
                row[f"sensitive_to_own_{lab.lower()}"] = own.get(k)
                row[f"other_class_{lab.lower()}"] = labels("Other" + lab)
            else:
                row[f"unexpected_{lab.lower()}"] = labels("Unexpected" + lab)
        rows.append(row)
    return pd.DataFrame(rows).sort_values(["model", "class", "layer"]).reset_index(drop=True)



def _complete_group(onto: Ontology, d, positive: set):
    """True if, for at least one expectation group with >= 2 feature kinds, every
    kind has a positive concept (e.g. SpotOnLeaf + Brown + Oval for RiceDO brown spot).
    None when the disease has no such group (TomatoDCO: one flat group per disease
    counts too, so the column is informative for both ontologies)."""
    groups = [gr["features"] for gr in d.groups if sum(1 for v in gr["features"].values() if v) >= 2]
    if not groups:
        return None
    for feats in groups:
        if all(any(c in onto.subclasses(f) for f in fillers for c in positive)
               for fillers in feats.values() if fillers):
            return True
    return False
