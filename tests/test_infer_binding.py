"""The proposed binding must reproduce the hand-written one.

Done-criterion: for TomatoDCO, RiceDO v1.1, RiceDO v1.2 and the WheatDO test ontology,
the binding proposed by ontoaudit.infer_binding gives the same disease expectations and
the same assessment summary as the hand-written binding.
"""
import os, subprocess, sys, tempfile
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from ontoaudit.ontology import Ontology, local
from ontoaudit.infer_binding import BindingProposer, to_yaml


def tomato_names():
    """Concept names in the style of the ESWC 2024 concept folders (colorX, shapeX, symptom)."""
    o = Ontology(os.path.join(ROOT, "ontologies/TomatoDCO_leafoutline.owl"))
    rows, cols = set(), set()
    for d in o.diseases.values():
        for k, v in d.asserted.items():
            for x in v:
                n = local(x)
                if k == "hasSymptom":
                    rows.add((n, "texture"))
                elif k == "hasShape":
                    rows.add(("shape" + n.replace("LeafOutline_", ""), "shape"))
                else:
                    cols.add(n)
    rows |= {("color" + c, "color") for c in cols}
    return pd.DataFrame([(c, n, f) for c in sorted(o.diseases) for n, f in sorted(rows)],
                        columns=["class", "concept", "family_file"])


CASES = [  # ontology, hand-written binding, TCAV for inference, TCAV for the audit, class mapping
    ("ontologies/TomatoDCO_leafoutline.owl", "bindings/tomatodco.yaml", None, "tests/synthetic_tcav.csv", None),
    ("ontologies/RiceDO_v1.2.owl", "bindings/ricedo.yaml", "examples/rice/tcav_rice.csv",
     "examples/rice/tcav_rice.csv", "examples/rice/class_mapping.csv"),
    ("ontologies/RiceDO_v1.1.owl", "bindings/ricedo.yaml", "examples/rice/tcav_rice.csv",
     "examples/rice/tcav_rice.csv", "examples/rice/class_mapping.csv"),
    ("tests/new_ontology/WheatDO.ttl", "tests/new_ontology/wheatdo.yaml", "tests/new_ontology/tcav.csv",
     "tests/new_ontology/tcav.csv", "tests/new_ontology/classes.csv"),
]


def _summary(onto, binding, tcav, mapping):
    out = tempfile.mkdtemp()
    args = [sys.executable, "-m", "ontoaudit.cli", "--tcav", tcav, "--ontology", onto,
            "--binding", binding, "--out", out] + (["--mapping", mapping] if mapping else [])
    subprocess.run(args, cwd=ROOT, check=True, capture_output=True)
    return pd.read_csv(os.path.join(out, "summary.csv")).sort_values(["model", "class", "layer"]).reset_index(drop=True)


def test_proposed_binding_reproduces_manual():
    for onto, manual, infer_tcav, audit_tcav, mapping in CASES:
        onto_p = os.path.join(ROOT, onto)
        if not os.path.exists(onto_p):  # RiceDO is downloaded separately (see README)
            continue
        df = tomato_names() if infer_tcav is None else pd.read_csv(os.path.join(ROOT, infer_tcav))
        m = pd.read_csv(os.path.join(ROOT, mapping)) if mapping else None
        p = BindingProposer(onto_p, df, m)
        path = tempfile.mktemp(suffix=".yaml")
        with open(path, "w") as f:
            f.write(to_yaml(p.propose(), p.review, p.log))
        a, b = Ontology(onto_p, os.path.join(ROOT, manual)), Ontology(onto_p, path)
        assert set(a.diseases) == set(b.diseases), onto
        for n in a.diseases:
            assert a.diseases[n].asserted == b.diseases[n].asserted, (onto, n)
        sa = _summary(onto_p, os.path.join(ROOT, manual), os.path.join(ROOT, audit_tcav),
                      os.path.join(ROOT, mapping) if mapping else None)
        sb = _summary(onto_p, path, os.path.join(ROOT, audit_tcav),
                      os.path.join(ROOT, mapping) if mapping else None)
        assert sa.astype(str).equals(sb.astype(str)), onto


if __name__ == "__main__":
    test_proposed_binding_reproduces_manual()
    print("ok")
