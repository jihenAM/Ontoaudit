"""SYNTHETIC rice TCAV table for testing the RiceDO path end to end.

No rice model has been trained or probed: the numbers are generated with planted
patterns so that each assessment type appears. Do not report these as results.
Classes follow the Sethy et al. rice leaf dataset (Bacterial blight, Blast,
Brownspot, Tungro); concept names follow the 2024 naming style (family prefix).
"""
import sys
import numpy as np, pandas as pd

rng = np.random.default_rng(1)
classes = ["Bacterial_blight", "Blast", "Brownspot", "Tungro"]
concepts = {  # concept folder -> family_file
    "texture_SpotOnLeaf": "texture", "texture_LesionOnLeaf": "texture", "texture_PimpleOnLeaf": "texture",
    "texture_DryOnLeaf": "texture", "texture_porous": "texture",
    "shapeCircular": "shape", "shapeOval": "shape", "shapeEye": "shape", "shapeHalo": "shape",
    "colorBrown": "color", "colorDarkBrown": "color", "colorGray": "color", "colorYellow": "color",
    "colorBlack": "color", "colorOrange": "color",
}
relied = {
    "Brownspot": {"texture_SpotOnLeaf", "colorBrown", "shapeOval"},                 # planted: complete group
    "Blast": {"texture_SpotOnLeaf", "shapeEye", "colorGray", "texture_PimpleOnLeaf"},  # planted: own + foreign symptom
    "Bacterial_blight": {"shapeEye", "colorYellow"},                                 # planted: foreign shape only
    "Tungro": {"colorYellow", "texture_porous"},                                     # planted: colour + unmapped only
}
rows = []
for c in classes:
    for layer in ["mixed8", "mixed9", "mixed10"]:
        for k, fam in concepts.items():
            hit = k in relied[c] and not (c == "Tungro" and layer == "mixed8")
            mean = rng.uniform(0.75, 0.95) if hit else rng.uniform(0.3, 0.6)
            p = rng.uniform(1e-6, 1e-4) if hit else rng.uniform(0.1, 0.9)
            rows.append(dict(model="SYNTHETIC_rice", **{"class": c}, concept=k, family_file=fam,
                             layer=layer, mean=mean, std=0.05, random_mean=0.5, p_value=p))
pd.DataFrame(rows).to_csv(sys.argv[1], index=False)
