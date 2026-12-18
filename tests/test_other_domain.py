"""ontoaudit outside plant pathology: feature kinds other than symptom, shape and colour.

Done-criteria, on the invented SkinTest fixture (border, structure and pigment):
  1. with a hand-written binding, the outcomes are the designed ones
     (melanoma consistent, nevus suspicious, basal cell carcinoma mixed);
  2. the proposed binding finds the same properties, roots and expectations, sets every
     new kind to 'decisive' and marks its role for review; once the pigment role is set
     to 'informative', the assessments equal those of the hand-written binding;
  3. the knowledge graph names each kind (oa:expectsBorder ...) with its role, so the
     competency queries work without knowing the kind names.
"""
import os, subprocess, sys, tempfile
import pandas as pd
import rdflib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from ontoaudit.ontology import Ontology, local
from ontoaudit.infer_binding import BindingProposer, to_yaml

D = os.path.join(HERE, "other_domain")
ONTO, BIND, TCAV = (os.path.join(D, f) for f in ("SkinTest.ttl", "skintest.yaml", "tcav.csv"))
OA = rdflib.Namespace("https://w3id.org/ontoaudit#")


def _run(binding):
    out = tempfile.mkdtemp()
    subprocess.run([sys.executable, "-m", "ontoaudit.cli", "--tcav", TCAV, "--ontology", ONTO,
                    "--binding", binding, "--out", out], cwd=ROOT, check=True, capture_output=True)
    return out


def _expectations(o):
    return {n: {k: sorted(local(x) for x in v) for k, v in d.asserted.items()} for n, d in o.diseases.items()}


def test_manual_binding_outcomes():
    out = _run(BIND)
    s = pd.read_csv(os.path.join(out, "summary.csv")).set_index("class")
    assert s.loc["melanoma", "outcome"] == "consistent"
    assert s.loc["nevus", "outcome"] == "suspicious"          # melanoma's irregular border only
    assert s.loc["basal_cell_carcinoma", "outcome"] == "mixed"
    assert s.loc["nevus", "other_class_border"] == "IrregularBorder"


def test_proposed_binding_needs_only_role_review():
    p = BindingProposer(ONTO, pd.read_csv(TCAV), None)
    b = p.propose()
    assert set(b["features"]) == {"hasBorder", "hasStructure", "hasPigment"}
    assert all(e["role"] == "decisive" for e in b["features"].values())
    assert {k for k in p.review} == {"hasBorder.role", "hasStructure.role", "hasPigment.role"}
    text = to_yaml(b, p.review, p.log)
    path = os.path.join(tempfile.mkdtemp(), "proposed.yaml")
    with open(path, "w") as f:
        f.write(text)
    assert _expectations(Ontology(ONTO, path)) == _expectations(Ontology(ONTO, BIND))
    reviewed = path.replace(".yaml", "_reviewed.yaml")
    with open(reviewed, "w") as f:   # the user's one decision: pigment is informative, like colour
        f.write(text.replace("roots: [PigmentColour], role: decisive", "roots: [PigmentColour], role: informative"))
    a = pd.read_csv(os.path.join(_run(BIND), "summary.csv"))
    b2 = pd.read_csv(os.path.join(_run(reviewed), "summary.csv"))[a.columns]
    pd.testing.assert_frame_equal(a, b2)


def test_kg_and_queries_without_kind_names():
    out = _run(BIND)
    g = rdflib.Graph().parse(os.path.join(out, "knowledge_graph.ttl"))
    assert (OA.expectsBorder, OA.featureRole, OA.Decisive) in g
    assert (OA.expectsPigment, OA.featureRole, OA.Informative) in g
    cq2 = pd.read_csv(os.path.join(out, "queries", "cq2_foreign_concepts_all_layers.csv"))
    pairs = {(local(d), local(c)) for d, c in zip(cq2["disease"], cq2["concept"])}
    assert ("Nevus", "IrregularBorder") in pairs
    # the assessment records the own-feature check per decisive kind, named after the kind
    nevus = [v for v in g.subjects(rdflib.RDF.type, OA.Assessment) if "nevus" in str(v)][0]
    assert g.value(nevus, OA.sensitiveToOwnBorder).toPython() is False
    assert g.value(nevus, OA.sensitiveToOwnPigment) is None          # informative: not an own-feature check
    cq1 = pd.read_csv(os.path.join(out, "queries", "cq1_own_symptom_per_layer.csv"))
    assert set(cq1["kind"]) == {"expectsBorder", "expectsStructure"}
