"""Checks for the generalised ontology reader (run: python -m pytest tests/ or python tests/test_generalisation.py).

Done-criteria:
  1. TomatoDCO read with the binding and by auto-detection gives the same expectations.
  2. RiceDO: diseases come from subClassOf + abnormalityGroup; lesion types (SpotOnLeaf)
     count as symptoms; 'Brown and DarkBrown' inside hasColor is read as alternatives.
  3. Concept mapping without a manual file reproduces the hand-made TomatoDCO mapping.
  4. Tomato end to end: 22 mixed / 4 consistent / 1 suspicious (needs the real TCAV table).
  5. Rice end to end on SYNTHETIC data: the planted patterns come out as planted.
"""
import os, subprocess, sys, tempfile
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from ontoaudit.ontology import Ontology, local
from ontoaudit.mapping import propose

TOMATO = os.path.join(ROOT, "ontologies", "TomatoDCO_leafoutline.owl")
RICE = os.path.join(ROOT, "ontologies", "RiceDO_v1.2.owl")
REAL_TCAV = os.environ.get("ONTOAUDIT_TCAV", os.path.join(ROOT, "examples", "tomato", "tcav_tomato.csv"))


def exp(o):
    return {n: {k: sorted(local(x) for x in v) for k, v in d.asserted.items()} for n, d in o.diseases.items()}


def test_tomato_binding_equals_auto():
    a = Ontology(TOMATO, os.path.join(ROOT, "bindings/tomatodco.yaml"))
    b = Ontology(TOMATO)
    assert exp(a) == exp(b) and len(a.diseases) == 9


def test_rice_groups():
    o = Ontology(RICE, os.path.join(ROOT, "bindings/ricedo.yaml"))
    d = o.diseases["RiceBrownSpotFungalDisease"]
    assert len(d.groups) == 3
    assert {"SpotOnLeaf"} == {local(x) for x in d.asserted["hasSymptom"]}
    assert {"Brown", "DarkBrown", "Gray"} <= {local(x) for x in d.asserted["hasColor"]}
    assert {"Circular", "Oval", "Halo"} == {local(x) for x in d.asserted["hasShape"]}
    assert "SpotOnLeaf" not in o.diseases          # symptom classes are not diseases
    assert o.family_of(o.iri("SpotOnLeaf")) == "hasSymptom"


def test_tomato_mapping_without_manual_file():
    if not os.path.exists(REAL_TCAV):
        return
    df = pd.read_csv(REAL_TCAV)
    o = Ontology(TOMATO, os.path.join(ROOT, "bindings", "tomatodco.yaml"))
    hints = dict(zip(df["concept"], df["family_file"]))
    m = propose(sorted(df["concept"].unique()), o, o.terms(), None, o.binding.strip_prefixes, hints=hints)
    assert local(m["shapeBacterialSpot"].iri) == "LeafOutline_BacterialSpot"
    assert local(m["colorDarkBrown"].iri) == "DarkBrown"
    assert all(v.iri is not None for v in m.values())


def _run(args):
    out = tempfile.mkdtemp()
    subprocess.run([sys.executable, "-m", "ontoaudit.cli", *args, "--out", out], cwd=ROOT, check=True,
                   capture_output=True)
    return pd.read_csv(os.path.join(out, "summary.csv"))


def test_tomato_end_to_end():
    if not os.path.exists(REAL_TCAV):
        return
    s = _run(["--tcav", REAL_TCAV, "--ontology", TOMATO, "--binding", "bindings/tomatodco.yaml"])
    assert s["outcome"].value_counts().to_dict() == {"mixed": 22, "consistent": 4, "suspicious": 1}


RICE_CLASSES = {"Bacterial_blight": "RiceBacterialBlightDisease", "Blast": "RiceBlastFungalDisease",
                "Brownspot": "RiceBrownSpotFungalDisease", "Tungro": "RiceTungroViralDisease"}


def _rice_class_mapping(d):
    """Class names of the dataset -> RiceDO diseases, as make_rice_concepts.py writes them."""
    path = os.path.join(d, "class_mapping.csv")
    pd.DataFrame([{"kind": "class", "name": k, "iri": "http://purl.obolibrary.org/obo/" + v}
                  for k, v in RICE_CLASSES.items()]).to_csv(path, index=False)
    return path


def test_rice_synthetic_end_to_end():
    tcav = os.path.join(tempfile.mkdtemp(), "rice_synth.csv")
    subprocess.run([sys.executable, os.path.join(HERE, "make_synthetic_rice.py"), tcav], check=True)
    s = _run(["--tcav", tcav, "--ontology", RICE, "--binding", "bindings/ricedo.yaml",
              "--mapping", _rice_class_mapping(os.path.dirname(tcav))]).set_index(["class", "layer"])
    assert (s.xs("Brownspot")["outcome"] == "consistent").all()
    assert (s.xs("Brownspot")["complete_group_matched"]).all()
    assert (s.xs("Blast")["outcome"] == "mixed").all()
    assert s.loc[("Tungro", "mixed8"), "outcome"] == "uninformative"
    assert (s.xs("Bacterial_blight")["unchecked_feature"] == "shapeEye").all()


def test_image_and_layer_provenance():
    """Image-level provenance: concept images -> source images -> groups -> splits;
    one oa:Layer per named layer and one oa:CAV per (layer, concept)."""
    import rdflib
    d = tempfile.mkdtemp()
    tcav = os.path.join(d, "rice_synth.csv")
    subprocess.run([sys.executable, os.path.join(HERE, "make_synthetic_rice.py"), tcav], check=True)
    split = pd.DataFrame([dict(source_path=f"/data/{c}/{c}_{i}.jpg", **{"class": c}, split=sp, group=f"{c}_g{i}")
                          for c, sp in (("Blast", "train"), ("Brownspot", "train"), ("Tungro", "test"))
                          for i in range(3)])
    images = pd.DataFrame(
        [dict(concept="texture_SpotOnLeaf", file=f"SpotOnLeaf_{c}_{i:03d}.jpg", source_image=f"/data/{c}/{c}_{i}.jpg",
              source_class=c, bbox="0,0,96,96", method="lesion crop") for c in ("Blast", "Brownspot") for i in range(3)]
        + [dict(concept="colorYellow", file=f"colorYellow_{i:03d}.jpg", source_image=f"/data/Tungro/Tungro_{i}.jpg",
                source_class="Tungro", bbox="0,0,96,96", method="recoloured leaf texture") for i in range(3)])
    split.to_csv(os.path.join(d, "split.csv"), index=False)
    images.to_csv(os.path.join(d, "provenance.csv"), index=False)
    out = os.path.join(d, "out")
    subprocess.run([sys.executable, "-m", "ontoaudit.cli", "--tcav", tcav, "--ontology", RICE,
                    "--binding", "bindings/ricedo.yaml", "--mapping", _rice_class_mapping(d), "--concept-images", os.path.join(d, "provenance.csv"),
                    "--split", os.path.join(d, "split.csv"), "--out", out], cwd=ROOT, check=True, capture_output=True)
    kg = rdflib.Graph().parse(os.path.join(out, "knowledge_graph.ttl"))
    OA = rdflib.Namespace("https://w3id.org/ontoaudit#")
    assert len(set(kg.subjects(rdflib.RDF.type, OA.Layer))) == 3          # mixed8, mixed9, mixed10
    assert len(set(kg.subjects(rdflib.RDF.type, OA.CAV))) == 3 * 15
    assert len(set(kg.subjects(rdflib.RDF.type, OA.ConceptImage))) == 9
    q = pd.read_csv(os.path.join(out, "queries", "cq15_concept_image_provenance.csv"))
    spot = q[q["concept"] == "SpotOnLeaf"]
    yellow = q[q["concept"] == "Yellow"]
    assert len(spot) and spot["inTraining"].all() and not spot["inTCAVTargets"].any()
    assert len(yellow) and yellow["inTCAVTargets"].all() and not yellow["inTraining"].any()
    assert set(spot["layerName"]) <= {"mixed8", "mixed9", "mixed10"}


def test_new_ontology_needs_only_binding_and_class_mapping():
    """A made-up ontology (WheatDO) with other property names, a grouping property,
    both axiom styles and prefixed concept names: only a binding and a class mapping
    file are written; no code changes."""
    d = os.path.join(HERE, "new_ontology")
    s = _run(["--tcav", os.path.join(d, "tcav.csv"), "--ontology", os.path.join(d, "WheatDO.ttl"),
              "--binding", os.path.join(d, "wheatdo.yaml"), "--mapping", os.path.join(d, "classes.csv")])
    out = dict(zip(s["class"], s["outcome"]))
    assert out == {"yellow_rust": "consistent", "septoria": "suspicious"}


def test_undefined_feature_is_reported():
    """RiceDO v1.2 contains Discoloration but no disease uses it. A Tungro explanation
    that relies on it is neither own nor foreign; it must still be reported."""
    import numpy as np
    d = tempfile.mkdtemp()
    rows = []
    for c in ("Tungro", "Blast"):
        for k, f in (("texture_Discoloration", "texture"), ("texture_SpotOnLeaf", "texture"),
                     ("colorYellow", "color"), ("shapeEye", "shape")):
            hit = (c == "Tungro" and k == "texture_Discoloration") or (c == "Blast" and k in ("texture_SpotOnLeaf", "shapeEye"))
            rows.append(dict(model="toy", **{"class": c}, concept=k, family_file=f, layer="mixed8",
                             mean=0.9 if hit else 0.45, p_value=1e-6 if hit else 0.6, random_mean=0.5))
    tcav = os.path.join(d, "t.csv"); pd.DataFrame(rows).to_csv(tcav, index=False)
    s = _run(["--tcav", tcav, "--ontology", RICE, "--binding", "bindings/ricedo.yaml",
              "--mapping", _rice_class_mapping(d)]).set_index("class")
    assert "Discoloration" in str(s.loc["Tungro", "undefined_feature"])
    assert str(s.loc["Blast", "undefined_feature"]) in ("", "nan")


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f(); print("ok", name)
