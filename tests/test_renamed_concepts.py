"""The mapping and the proposed binding do not depend on concepts being named after
ontology classes. The rice TCAV table with 17 renamed concepts (prefixes such as
color_, shape_, symptom_ and lesion_, snake_case, and the British spelling
'discolouration') gives exactly the same assessments as the original names; only the
fuzzy link discolouration -> Discoloration is marked for review."""
import os, subprocess, sys, tempfile
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EX = os.path.join(ROOT, "examples", "rice")


def _run(tcav):
    out = tempfile.mkdtemp()
    subprocess.run([sys.executable, "-m", "ontoaudit.cli", "--tcav", os.path.join(EX, tcav),
                    "--ontology", os.path.join(ROOT, "ontologies", "RiceDO_v1.2.owl"),
                    "--binding", "auto", "--mapping", os.path.join(EX, "class_mapping.csv"),
                    "--loose-matching", "--out", out], cwd=ROOT, check=True, capture_output=True)
    return out


def test_renamed_concepts_give_same_assessments():
    a, b = _run("tcav_rice.csv"), _run("tcav_rice_renamed.csv")
    cols = ["class", "layer", "outcome", "alignment", "colour_alignment"]
    sa = pd.read_csv(os.path.join(a, "summary.csv"))[cols]
    sb = pd.read_csv(os.path.join(b, "summary.csv"))[cols]
    pd.testing.assert_frame_equal(sa, sb)
    m = pd.read_csv(os.path.join(b, "mapping.csv"))
    concepts = m[m.iloc[:, 0] == "concept"]
    review = set(concepts[concepts["review"].astype(str).str.lower().isin(["yes", "true"])].iloc[:, 1])
    assert review == {"discolouration"}
