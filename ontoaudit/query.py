"""Run the SPARQL competency queries in ontoaudit/queries/ over a knowledge graph."""
from __future__ import annotations

import glob
import os

import pandas as pd
import rdflib

from .ontology import local

QDIR = os.path.join(os.path.dirname(__file__), "queries")


def _cell(v):
    if v is None:
        return None
    if isinstance(v, rdflib.URIRef):
        return local(v)
    return v.toPython() if isinstance(v, rdflib.Literal) else str(v)


OA = rdflib.Namespace("https://w3id.org/ontoaudit#")
LITERAL_VARS = {"layer", "layerName"}   # these variables hold layer names as literals


def resolve(kg: rdflib.Graph, var: str, value: str):
    """Turn a user-given value into an RDF term: a layer name stays a literal; any
    other value is matched against TCAV names (oa:sourceName of the mappings),
    rdfs:label and local names, so that 'Blast' finds RiceBlastFungalDisease."""
    if var in LITERAL_VARS:
        return rdflib.Literal(value)
    v = value.lower()
    for m in kg.subjects(OA.sourceName, None):
        if str(kg.value(m, OA.sourceName)).lower() == v and kg.value(m, OA.mappedTo) is not None:
            return kg.value(m, OA.mappedTo)
    for s, lab in kg.subject_objects(rdflib.RDFS.label):
        if isinstance(s, rdflib.URIRef) and str(lab).lower() == v:
            return s
    for t in set(kg.subjects()) | set(kg.objects()):
        if isinstance(t, rdflib.URIRef) and local(t).lower() == v:
            return t
    raise ValueError(f"no term in the graph matches {var}={value!r}")


def instantiate(query: str, bindings: dict) -> str:
    """Instantiate a competency query as a template: bind some of its variables
    with a VALUES block at the start of the WHERE clause. Variables the query does
    not use, or aggregates over, are ignored, so one set of bindings can be applied
    to all queries."""
    import re
    agg = r"\(\s*(COUNT|SUM|AVG|MIN|MAX|SAMPLE|GROUP_CONCAT)\s*\(\s*(DISTINCT\s+)?\?{}\b"
    # a variable that the query aggregates over (e.g. COUNT(DISTINCT ?layer) in CQ2,
    # "in every layer") is not bound, since binding it would change the question
    used = {k: v for k, v in bindings.items()
            if re.search(r"\?" + re.escape(k) + r"\b", query)
            and not re.search(agg.format(re.escape(k)), query, re.I)}
    if not used:
        return query
    head = " ".join(f"?{k}" for k in used)
    row = " ".join(v.n3() for v in used.values())
    i = query.upper().index("WHERE")
    j = query.index("{", i) + 1
    return query[:j] + f"\n  VALUES ({head}) {{ ({row}) }}\n" + query[j:]


def run_queries(kg: rdflib.Graph, out_dir: str, qdir: str = QDIR, bind: dict | None = None,
                only: list[str] | None = None) -> dict[str, pd.DataFrame]:
    """Run all competency queries (or those whose name starts with one of `only`),
    optionally instantiated with `bind`, e.g. {"disease": "Blast", "layer": "mixed9"}."""
    os.makedirs(out_dir, exist_ok=True)
    terms = {k: resolve(kg, k, v) for k, v in (bind or {}).items()}
    results = {}
    for path in sorted(glob.glob(os.path.join(qdir, "*.rq"))):
        name = os.path.basename(path)[:-3]
        if only and not any(name == o or name.startswith(o + "_") for o in only):
            continue
        res = kg.query(instantiate(open(path).read(), terms))
        df = pd.DataFrame([[_cell(v) for v in row] for row in res], columns=[str(v) for v in res.vars])
        if "splits" in df.columns:    # GROUP_CONCAT has no fixed order: sort the split names
            df["splits"] = df["splits"].map(lambda v: ",".join(sorted(str(v).split(","))) if isinstance(v, str) else v)
        df.to_csv(os.path.join(out_dir, name + ".csv"), index=False)
        results[name] = df
    return results


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Run the competency queries over a knowledge graph, "
                                 "optionally instantiated, e.g. --bind disease=Blast --bind layer=mixed9")
    ap.add_argument("kg"); ap.add_argument("out")
    ap.add_argument("--bind", action="append", default=[], metavar="VAR=VALUE",
                    help="bind a query variable (disease, layer, model, concept, ...)")
    ap.add_argument("--cq", action="append", metavar="cq5", help="run only these queries")
    a = ap.parse_args()
    g = rdflib.Graph(); g.parse(a.kg)
    binds = dict(b.split("=", 1) for b in a.bind)
    for n, df in run_queries(g, a.out, bind=binds, only=a.cq).items():
        print(f"{n}: {len(df)} rows")
