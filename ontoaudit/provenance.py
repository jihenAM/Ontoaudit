"""Where do the concept images come from?

Concept provenance is recorded so that users can see, for each positive sensitivity,
whether its concept images were made from images of the class being explained (e.g.
lesion windows cut from Early blight leaves), from another disease's images, or
synthetically, and from which data splits they come.

Provenance table columns:
  concept        concept name as in the TCAV table
  method         how the images were generated (free text)
  source_class   ontology class name(s) of the disease(s) whose images were used,
                 separated by ';', or empty
  disjoint       'true' if the source images are separate from the TCAV target images,
                 'false' if they overlap, 'unknown' otherwise
"""
from __future__ import annotations

import pandas as pd
import rdflib
from rdflib import Literal, RDF, RDFS

from .ontology import Ontology, local
from .to_rdf import EX, OA, PROV, norm

METHODS_2024 = {  # family of the concept file -> generation method of XAI_TCAV_ONTO (ESWC 2024)
    "color": "synthetic single-colour images with noise (generate_color_concept)",
    "texture": "greyscale texture tiles cut from segmented disease images (generate_symptom_concept)",
    "shape": "outer leaf outline drawn from segmented disease images (generate_shape_concept)",
}


def infer_2024(df: pd.DataFrame, onto: Ontology, concept_map, disjoint: str = "unknown") -> pd.DataFrame:
    """Provenance for concepts made with the 2024 generation code: colours are
    synthetic; symptom and shape images come from the disease that the ontology
    attaches the concept to."""
    owner = {}
    for d in onto.diseases.values():
        for p in ("hasSymptom", "hasShape"):
            for c in d.asserted.get(p, ()):
                owner[c] = d.name
    rows = []
    for concept, fam in df[["concept", "family_file"]].drop_duplicates().itertuples(index=False):
        iri = concept_map.get(concept)
        src = owner.get(iri, "") if fam in ("texture", "shape") else ""
        rows.append({"concept": concept, "method": METHODS_2024.get(fam, "unknown"),
                     "source_class": src, "disjoint": disjoint if src else ""})
    return pd.DataFrame(rows)


def to_graph(prov: pd.DataFrame, onto: Ontology, concept_map) -> rdflib.Graph:
    g = rdflib.Graph()
    for _, r in prov.iterrows():
        cs = EX["conceptset_" + norm(r["concept"])]
        g.add((cs, RDF.type, OA.ConceptImageSet))
        g.add((cs, RDF.type, PROV.Collection))
        g.add((cs, RDFS.label, Literal(str(r["concept"]))))
        iri = concept_map.get(r["concept"])
        if iri is not None:
            g.add((cs, OA.represents, iri))
        g.add((cs, OA.generationMethod, Literal(str(r["method"]))))
        src = str(r.get("source_class") or "").strip()
        if src and src.lower() != "nan":
            # several source classes may be given, separated by ';'
            for one in [x.strip() for x in src.split(";") if x.strip()]:
                imgs = EX["images_" + norm(one)]
                g.add((imgs, RDF.type, OA.ClassImageSet))
                g.add((imgs, OA.imagesOfClass, onto.iri(one)))
                g.add((cs, PROV.wasDerivedFrom, imgs))
            g.add((cs, OA.disjointFromTCAVTargets, Literal(str(r.get("disjoint") or "unknown"))))
    return g


def link_responses(data: rdflib.Graph) -> None:
    """Attach each concept response to the image set it was tested with."""
    for r in list(data.subjects(RDF.type, OA.ConceptResponse)):
        label = data.value(r, OA.conceptLabel)
        data.add((r, OA.conceptImageSet, EX["conceptset_" + norm(label)]))


def basis(data: rdflib.Graph, profile, response) -> str:
    """'own-class images' | 'other-class images' | 'class-independent' | 'unknown'"""
    cs = data.value(response, OA.conceptImageSet)
    if cs is None or (cs, RDF.type, OA.ConceptImageSet) not in data:
        return "unknown"
    srcs = {data.value(imgs, OA.imagesOfClass) for imgs in data.objects(cs, PROV.wasDerivedFrom)} - {None}
    if not srcs:
        return "class-independent"
    return "own-class images" if data.value(profile, OA.targetClass) in srcs else "other-class images"
