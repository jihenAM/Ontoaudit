"""Propose a mapping from TCAV concept / class names to ontology classes.

TCAV concept folders are named by whoever made them (colorBrown, shapeEarlyBlight,
brown_spot_lesion, ...). The proposer tries, in this order, and records which
rule matched and with what score:

  1. manual       the user's mapping CSV (always wins; '' or 'none' = no match)
  2. exact        normalised local name          'BacterialSpotsOnLeaf' -> BacterialSpotsOnLeaf
  3. label        normalised rdfs:label / skos labels
  4. stripped     after removing known prefixes on both sides ('color', 'shape', crop
                  names; ontology-side prefixes such as TomatoDCO's 'LeafOutline_')
                                                  'colorDarkBrown'   -> DarkBrown
                                                  'shapeEarlyBlight' -> LeafOutline_EarlyBlight
  anything else   no match (method 'none', review = yes): add it to the manual CSV.

Two looser rules are available but OFF by default (loose=True / --loose-matching),
because a wrong automatic link is worse than an unmatched name:
  5. contains     the only candidate whose name contains the stripped name
                                                  'Brown_spot' -> RiceBrownSpotFungalDisease
  6. fuzzy        difflib similarity >= cutoff on the normalised strings; review = yes

If the TCAV table has a family column (color / shape / texture), candidates are
restricted to the ontology classes of that feature kind; this resolves e.g.
'shapeBacterialSpot' -> LeafOutline_BacterialSpot instead of BacterialSpotsOnLeaf.
Matches from 'stripped', 'contains', 'fuzzy' (and no match) are marked for review,
except a stripped match confirmed by the family column ('stripped+family'). The result is written to
mapping.csv (kind,name,iri,method,score,review) and, in the KG, as
oa:ConceptMapping nodes so that every concept link carries its own provenance.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

import rdflib

from .ontology import Ontology, local


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


@dataclass
class Match:
    iri: rdflib.URIRef | None
    method: str
    score: float

    @property
    def review(self) -> bool:
        return self.method in ("stripped", "contains", "fuzzy", "none")


def _strip(n: str, prefixes) -> str:
    out = norm(n)
    for p in sorted(prefixes, key=len, reverse=True):
        p = norm(p)
        if out.startswith(p) and len(out) > len(p):
            out = out[len(p):]
    return out


FAMILY_HINT = {"color": "hasColor", "colour": "hasColor", "shape": "hasShape",
               "texture": "hasSymptom", "symptom": "hasSymptom"}


def propose(names, onto: Ontology, candidates: dict[str, rdflib.URIRef],
            manual: dict[str, str] | None = None, prefixes=(), cutoff: float = 0.85,
            hints: dict[str, str] | None = None, loose: bool = False) -> dict[str, Match]:
    """hints: name -> family of the concept folder (color/shape/texture), if the
    TCAV table has one; candidates are then restricted to that feature kind and a
    stripped match that agrees with the hint needs no review."""
    out: dict[str, Match] = {}
    if hints:
        groups: dict[str | None, list] = {}
        for n in names:
            groups.setdefault(onto.kind_for_family(hints.get(n, "")), []).append(n)
        for kind, ns in groups.items():
            cands = candidates if kind is None else \
                {k: v for k, v in candidates.items() if onto.family_of(v) == kind}
            res = propose(ns, onto, cands, manual, prefixes, cutoff, None, loose)
            for n, m in res.items():
                if kind is not None and m.method == "stripped":
                    m = Match(m.iri, "stripped+family", 0.98)
                out[n] = m
        return out
    by_name: dict[str, rdflib.URIRef] = {}
    by_label: dict[str, rdflib.URIRef] = {}
    for n, iri in candidates.items():
        by_name.setdefault(norm(n), iri)
        for lab in onto.labels(iri)[1:]:
            by_label.setdefault(norm(lab), iri)
    by_stripped: dict[str, rdflib.URIRef] = {}
    for n, iri in candidates.items():
        st = _strip(n, prefixes)
        if st != norm(n):
            by_stripped.setdefault(st, iri)
    keys = list(by_name)
    for n in names:
        if manual and n in manual:
            v = str(manual[n]).strip()
            iri = None if v.lower() in ("", "none", "nan") else candidates.get(v, onto.iri(v))
            out[n] = Match(iri, "manual", 1.0)
            continue
        k = norm(n)
        if k in by_name:
            out[n] = Match(by_name[k], "exact", 1.0); continue
        if k in by_label:
            out[n] = Match(by_label[k], "label", 1.0); continue
        s = _strip(n, prefixes)
        if s in by_name:
            out[n] = Match(by_name[s], "stripped", 0.95); continue
        if s in by_label:
            out[n] = Match(by_label[s], "stripped", 0.95); continue
        if s in by_stripped:
            out[n] = Match(by_stripped[s], "stripped", 0.95); continue
        if not loose:
            out[n] = Match(None, "none", 0.0); continue
        hits = {by_name[c] for c in keys if len(s) >= 4 and s in c}
        if len(hits) == 1:
            out[n] = Match(hits.pop(), "contains", 0.9); continue
        best = difflib.get_close_matches(s, keys, n=1, cutoff=cutoff)
        if best:
            score = difflib.SequenceMatcher(None, s, best[0]).ratio()
            out[n] = Match(by_name[best[0]], "fuzzy", round(score, 2))
        else:
            out[n] = Match(None, "none", 0.0)
    return out


def to_rows(kind: str, matches: dict[str, Match]):
    return [{"kind": kind, "name": n, "iri": str(m.iri) if m.iri is not None else "none",
             "method": m.method, "score": m.score, "review": "yes" if m.review else ""}
            for n, m in matches.items()]
