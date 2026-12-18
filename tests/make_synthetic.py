"""Synthetic TCAV table with known, planted problems (for testing only)."""
import numpy as np, pandas as pd, sys
rng = np.random.default_rng(0)
classes = ["BacterialSpot","EarlyBlight","Healthy","LateBlight","LeafMold","MosaicVirus",
           "SeptoriaLeafSpot","TargetSpot","TwoSpottedSpiderMite","YellowLeafCurlVirus"]
own = {"BacterialSpot":"bacterial_spots_on_leaf","EarlyBlight":"early_blight_spots_on_leaf",
       "LateBlight":"late_blight_spots_on_leaf","LeafMold":"mold_on_leaf","MosaicVirus":"mosaic_patches_on_leaf",
       "SeptoriaLeafSpot":"septoria_spots_on_leaf","TargetSpot":"target_spots_on_leaf",
       "TwoSpottedSpiderMite":"mite_damage_on_leaf","YellowLeafCurlVirus":"curl_on_leaf"}
colors = ["yellow","brown","black","dark_brown","purple","white","gray_white","light_green"]
textures = ["blotchy","porous","wrinkled"]
concepts = list(own.values()) + colors + textures
relied = {c:{own[c],"yellow"} for c in own}
relied["EarlyBlight"] |= {"brown","black"}
relied["LateBlight"] = {"brown"}                                   # planted: incomplete
relied["MosaicVirus"] |= {"purple"}                                # planted: unexpected colour
relied["TwoSpottedSpiderMite"] = {"early_blight_spots_on_leaf","porous","yellow"}  # planted: bias
relied["Healthy"] = {"light_green"}
rows=[]
for c in classes:
    for layer in ["mixed8","mixed9","mixed10"]:
        for k in concepts:
            hit = k in relied[c] and not (c=="SeptoriaLeafSpot" and layer=="mixed8")  # planted: uninformative
            mean = rng.uniform(0.75,0.95) if hit else rng.uniform(0.3,0.6)
            p = rng.uniform(1e-6,1e-4) if hit else rng.uniform(0.1,0.9)
            rows.append(dict(model="InceptionV3",**{"class":c},concept=k,layer=layer,mean=mean,std=0.05,p_value=p))
pd.DataFrame(rows).to_csv(sys.argv[1], index=False)
