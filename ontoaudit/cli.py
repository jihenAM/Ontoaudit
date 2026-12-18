"""ontoaudit: check class-level explanations against an OWL disease ontology.

Usage:
  python -m ontoaudit.cli --tcav results.csv --ontology TomatoDCO.owl --out out/ \
      [--binding bindings/tomatodco.yaml | --binding auto] [--mapping mapping.csv] \
      [--alpha 0.05] [--no-bonferroni] [--min-score 0.5]

Any ontology that describes classes by visual features (by default symptom / shape / colour properties)
can be used; --binding says which properties and class roots play these roles
(see bindings/ and docs/generalisation.md). Without --binding they are auto-detected.

Run once without --mapping, check out/mapping.csv (rows with review = yes),
correct it, then rerun with --mapping out/mapping.csv.
"""
from __future__ import annotations

import argparse
import os

import pandas as pd

from .ontology import Ontology, local
from .report import figure
from .shapes import build_shapes
from .to_rdf import build_mapping, load_table, mark_significant, to_graph
from .mapping import propose, to_rows
from .validate import run, summarise
from .kg import build_kg, name_shared_lists
from .provenance import infer_2024, link_responses, to_graph as prov_graph
from .query import run_queries


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tcav", required=True)
    ap.add_argument("--ontology", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--binding", "--profile", dest="binding",
                    help="ontology binding (YAML), or 'auto' to propose it from the TCAV class and concept "
                         "names (written to out/proposed_binding.yaml for review); --profile = old name")
    ap.add_argument("--mapping", help="CSV with columns kind,name,iri[,method,score,review] (kind = concept|class)")
    ap.add_argument("--nonselective-share", type=float, default=None,
                    help="optional: label an explanation 'non-selective' if it is positive for at least "
                         "this share of the tested concepts (off by default; such explanations are "
                         "assessed like any other)")
    ap.add_argument("--loose-matching", action="store_true",
                    help="also try substring and fuzzy matches for unmatched names (off by default; review them)")
    ap.add_argument("--alpha", type=float, default=0.05)
    ap.add_argument("--no-bonferroni", action="store_true")
    ap.add_argument("--min-score", type=float, default=0.5)
    ap.add_argument("--confusion", help="confusion-matrix CSV (rows = true class) to add per-class recall")
    ap.add_argument("--architecture"); ap.add_argument("--dataset"); ap.add_argument("--training-strategy")
    ap.add_argument("--concept-provenance", help="CSV: concept,method,source_class,disjoint (see provenance.py)")
    ap.add_argument("--infer-provenance-2024", action="store_true",
                    help="concepts made with the XAI_TCAV_ONTO (ESWC 2024) generation code: infer provenance")
    ap.add_argument("--disjoint", default="unknown", choices=["true", "false", "unknown"],
                    help="with --infer-provenance-2024: are concept source images separate from TCAV target images?")
    ap.add_argument("--concept-images", help="CSV, one row per concept image: concept,file,source_image[,source_class,bbox,method] "
                                             "(provenance.csv of make_rice_concepts.py)")
    ap.add_argument("--split", help="CSV, one row per dataset image: source_path,class,split,group (split.csv of split_rice.py)")
    ap.add_argument("--train-split", default="train", help="split name the model was trained on")
    ap.add_argument("--tcav-target-split", default="test", help="split name TCAV was computed on")
    ap.add_argument("--colour-status", action="store_true",
                    help="let colour violations make an explanation 'suspicious' (default: reported only)")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)

    df = load_table(a.tcav)
    if a.binding == "auto":    # propose the binding from the TCAV class and concept names
        from .infer_binding import BindingProposer, to_yaml
        cmap = pd.read_csv(a.mapping, keep_default_na=False) if a.mapping else None
        p = BindingProposer(a.ontology, df, cmap)
        a.binding = os.path.join(a.out, "proposed_binding.yaml")
        with open(a.binding, "w") as f:
            f.write(to_yaml(p.propose(), p.review, p.log))
        print(f"Binding proposed automatically: {a.binding}"
              + (f" (review: {', '.join(p.review)})" if p.review else ""))
    onto = Ontology(a.ontology, a.binding)

    manual = {"concept": {}, "class": {}}
    if a.mapping:
        m = pd.read_csv(a.mapping, keep_default_na=False)
        for _, r in m.iterrows():
            manual[r["kind"]][str(r["name"])] = str(r["iri"])
    prefixes = list(onto.binding.strip_prefixes) + [onto.name]
    hints = None
    for col in ("family_file", "concept_family", "family"):
        if col in df.columns:
            hints = dict(zip(df["concept"], df[col].astype(str)))
            break
    c_match = propose(sorted(df["concept"].unique()), onto, onto.terms(), manual["concept"], prefixes,
                      hints=hints, loose=a.loose_matching)
    class_terms = {n: d.iri for n, d in onto.diseases.items()}
    k_match = propose(sorted(df["class"].unique()), onto, class_terms, manual["class"], prefixes,
                      loose=a.loose_matching)
    concept_map = {n: m.iri for n, m in c_match.items()}
    class_map = {n: m.iri for n, m in k_match.items()}

    # concept family = feature kind of the mapped ontology class (not the folder name)
    df["family"] = [onto.family_of(concept_map.get(c)) for c in df["concept"]]
    df = mark_significant(df, a.alpha, not a.no_bonferroni, a.min_score)

    mapping_rows = to_rows("concept", c_match) + to_rows("class", k_match)
    pd.DataFrame(mapping_rows).to_csv(os.path.join(a.out, "mapping.csv"), index=False)

    data = to_graph(df, onto, concept_map, class_map)
    prov_table = None
    if a.concept_provenance:
        prov_table = pd.read_csv(a.concept_provenance, keep_default_na=False)
    elif a.infer_provenance_2024:
        prov_table = infer_2024(df, onto, concept_map, a.disjoint)
    if prov_table is not None:
        prov_table.to_csv(os.path.join(a.out, "concept_provenance.csv"), index=False)
        data += prov_graph(prov_table, onto, concept_map)
        link_responses(data)
    shapes = build_shapes(onto)
    data.serialize(os.path.join(a.out, "explanations.ttl"), format="turtle")
    shapes.serialize(os.path.join(a.out, "shapes.ttl"), format="turtle")
    conforms, report = run(data, shapes)
    report.serialize(os.path.join(a.out, "validation_report.ttl"), format="turtle")

    summary = summarise(data, shapes, report, onto, nonselective_share=a.nonselective_share,
                        colour_status=a.colour_status)
    summary.to_csv(os.path.join(a.out, "summary.csv"), index=False)
    figure(summary, os.path.join(a.out, "audit"))
    recall = None
    if a.confusion:
        cm = pd.read_csv(a.confusion, index_col=0)
        names = {n: propose([n], onto, class_terms, manual["class"], prefixes + ["Tomato", "Rice", "Spidermites"],
                             loose=a.loose_matching)[n].iri
                 for n in cm.index}
        model = str(df["model"].iloc[0])
        recall = {(model, iri): (cm.loc[n, n] / cm.loc[n].sum(), cm.loc[n].sum())
                  for n, iri in names.items() if iri is not None}
    meta = {"architecture": a.architecture, "dataset": a.dataset, "training_strategy": a.training_strategy,
            "ontology_label": os.path.basename(a.ontology),
            "train_split": a.train_split, "tcav_target_split": a.tcav_target_split,
            "significance_rule": f"p < {a.alpha}" + ("" if a.no_bonferroni else " / n concepts in family")
                                 + f" and TCAV > {a.min_score}"}
    images = pd.read_csv(a.concept_images, keep_default_na=False) if a.concept_images else None
    split = pd.read_csv(a.split, keep_default_na=False) if a.split else None
    if split is not None and images is None:
        print("note: --split has no effect without --concept-images")
    kg = build_kg(data, report, summary, onto, meta, recall, mapping_rows, images, split)
    name_shared_lists(kg)  # so that the Turtle file round-trips with the same triples
    kg.serialize(os.path.join(a.out, "knowledge_graph.ttl"), format="turtle")
    qres = run_queries(kg, os.path.join(a.out, "queries"))
    print(f"Knowledge graph: {len(kg)} triples; {len(qres)} competency queries run")

    notes = onto.binding_report() + onto.discriminative_report()
    unmapped = [n for n, i in concept_map.items() if i is None]
    review = [r["name"] for r in mapping_rows if r["review"] == "yes"]
    with open(os.path.join(a.out, "ontology_notes.txt"), "w") as f:
        f.write("\n".join(notes) + "\n")
        f.write(f"Concepts without ontology match: {', '.join(unmapped) or 'none'}\n")

    print(f"{len(df)} TCAV tests; evidence status per concept family:")
    print(pd.crosstab(df["family"], df["evidence_status"]).to_string())
    print(f"positive sensitivity links (AboveRandom and TCAV > {a.min_score}): {int(df['positive'].sum())}")
    print(summary["outcome"].value_counts().to_string())
    print("\n".join(notes))
    print(f"Unmapped concepts: {', '.join(unmapped) or 'none'}")
    print(f"Mapping rows to review (out/mapping.csv, review = yes): {', '.join(review) or 'none'}")
    print(f"Outputs written to {a.out}")


if __name__ == "__main__":
    main()
