"""Turn a tidy TCAV results table into RDF class-level explanations.

Expected columns (names are case-insensitive):
    class, concept, layer, mean, p_value      (required)
    model, std, random_mean, random_std, n_concept_runs, n_random_runs,
    cav_accuracy                              (optional; see prepare_tcav.py)

One row = one (class, concept, layer) TCAV test against random concepts.
TCAV gives class-level evidence (the share of a class's images whose score rises
in the concept direction); it says nothing about individual predictions.
"""
from __future__ import annotations

import re

import pandas as pd
import rdflib
from rdflib import Literal, Namespace, RDF, RDFS, XSD

from .ontology import Ontology, local

OA = Namespace("https://w3id.org/ontoaudit#")      # explanation vocabulary
EX = Namespace("https://w3id.org/ontoaudit/data/")  # instance data
PROV = Namespace("http://www.w3.org/ns/prov#")

REQUIRED = ["class", "concept", "layer", "mean", "p_value"]


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def load_table(path: str) -> pd.DataFrame:
    df = pd.read_parquet(path) if path.endswith(".parquet") else pd.read_csv(path)
    df.columns = [c.strip().lower() for c in df.columns]
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"TCAV table is missing columns: {missing}. Found: {list(df.columns)}")
    if "model" not in df.columns:
        df["model"] = "model"
    return df


def mark_significant(df: pd.DataFrame, alpha: float = 0.05, bonferroni: bool = True,
                     min_score: float = 0.5) -> pd.DataFrame:
    """Assign each TCAV test an evidence status.

    significant   : p < alpha; with bonferroni, alpha is divided by the number of
                    concepts tested in the same family (symptom / colour / shape)
                    for that model / class / layer.
    direction     : the concept's mean TCAV score is compared with the mean of the
                    random-vs-random runs ('random_mean'), or 0.5 if not given.
    evidence_status = AboveRandom | BelowRandom | NotSignificant
    positive      : AboveRandom and mean > min_score. Only these become
                    oa:positivelySensitiveTo links (class-level sensitivity,
                    not reliance of individual predictions).
    """
    df = df.copy()
    keys = ["model", "class", "layer"] + (["family"] if "family" in df.columns else [])
    if bonferroni:
        m = df.groupby(keys)["concept"].transform("count")
        df["alpha_used"] = alpha / m
    else:
        df["alpha_used"] = alpha
    ref = df["random_mean"].fillna(0.5) if "random_mean" in df.columns else 0.5
    sig = df["p_value"] < df["alpha_used"]
    df["evidence_status"] = "NotSignificant"
    df.loc[sig & (df["mean"] > ref), "evidence_status"] = "AboveRandom"
    df.loc[sig & (df["mean"] < ref), "evidence_status"] = "BelowRandom"
    df["positive"] = (df["evidence_status"] == "AboveRandom") & (df["mean"] > min_score)
    df["significant"] = df["positive"]   # kept for backward compatibility
    return df


def concept_family(iri, onto: Ontology) -> str:
    """Feature kind of a mapped concept, read from the ontology hierarchy
    (no longer from the concept folder name)."""
    return onto.family_of(iri)


def build_mapping(names, ontology_terms: dict[str, rdflib.URIRef],
                  manual: dict[str, str] | None = None) -> dict[str, rdflib.URIRef | None]:
    """Map concept or class names to ontology IRIs by normalised name match,
    with manual overrides (value '' or 'none' = no domain match)."""
    lookup = {norm(k): v for k, v in ontology_terms.items()}
    out = {}
    for n in names:
        if manual and n in manual:
            v = manual[n].strip()
            out[n] = None if v.lower() in ("", "none", "nan") else ontology_terms.get(v, rdflib.URIRef(v))
        else:
            out[n] = lookup.get(norm(n))
    return out


OPTIONAL = {  # tidy-table column -> RDF property, datatype
    "std": ("stdTCAV", XSD.decimal), "random_mean": ("randomMean", XSD.decimal),
    "random_std": ("randomStd", XSD.decimal), "n_concept_runs": ("nConceptRuns", XSD.integer),
    "n_random_runs": ("nRandomRuns", XSD.integer), "cav_accuracy": ("cavAccuracy", XSD.decimal),
}


def to_graph(df: pd.DataFrame, onto: Ontology, concept_map, class_map) -> rdflib.Graph:
    """One oa:ClassExplanation per model x class x layer; one
    oa:ConceptResponse per tested concept, with all its statistics."""
    g = rdflib.Graph()
    g.bind("oa", OA); g.bind("ex", EX); g.bind("prov", PROV)
    g.bind(onto.prefix, rdflib.Namespace(onto.ns)); g.bind("obo", rdflib.Namespace("http://purl.obolibrary.org/obo/"))

    g.add((OA.NoDomainMatch, RDF.type, RDFS.Class))
    for (model, cls, layer), grp in df.groupby(["model", "class", "layer"]):
        key = f"{norm(model)}_{norm(cls)}_{norm(layer)}"
        e = EX["explanation_" + key]
        g.add((e, RDF.type, OA.ClassExplanation))
        g.add((e, OA.method, Literal("TCAV")))
        g.add((e, OA.model, EX["model_" + norm(model)]))
        g.add((EX["model_" + norm(model)], RDFS.label, Literal(str(model))))
        g.add((e, OA.bottleneck, Literal(str(layer))))
        g.add((e, OA.classLabel, Literal(str(cls))))
        target = class_map.get(cls)
        g.add((e, OA.targetClass, target if target is not None else OA.NoDomainMatch))
        for _, r in grp.iterrows():
            rel = EX[f"response_{key}_{norm(r['concept'])}"]
            g.add((rel, RDF.type, OA.ConceptResponse))
            g.add((e, OA.hasConceptResponse, rel))
            if bool(r["positive"]):
                g.add((e, OA.positivelySensitiveTo, rel))
            c_iri = concept_map.get(r["concept"]) or OA.NoDomainMatch
            g.add((rel, OA.testedConcept, c_iri))
            g.add((rel, OA.conceptLabel, Literal(str(r["concept"]))))
            g.add((rel, OA.evidenceStatus, OA[r["evidence_status"]]))
            if "family" in r:
                g.add((rel, OA.family, Literal(str(r["family"]))))
            g.add((rel, OA.alphaUsed, Literal(float(r["alpha_used"]), datatype=XSD.double)))
            g.add((rel, OA.meanTCAV, Literal(float(r["mean"]), datatype=XSD.decimal)))
            g.add((rel, OA.pValue, Literal(float(r["p_value"]), datatype=XSD.double)))
            for col, (prop, dt) in OPTIONAL.items():
                if col in r and pd.notna(r.get(col)):
                    v = int(r[col]) if dt == XSD.integer else float(r[col])
                    g.add((rel, OA[prop], Literal(v, datatype=dt)))
    return g


def ontology_terms(onto: Ontology) -> dict[str, rdflib.URIRef]:
    return onto.terms()
