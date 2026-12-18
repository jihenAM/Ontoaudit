# ontoaudit

**Ontology-based auditing of concept explanations for crop disease classifiers.**

ontoaudit checks class-level TCAV explanations of an image classifier against the
disease definitions of an OWL ontology. It derives SHACL shapes from the ontology,
validates the explanations against them, summarises the results in one assessment
per model, class and layer, and stores everything, with PROV-O provenance, in an
RDF knowledge graph that is queried with 16 SPARQL competency questions.

This repository accompanies the paper *Does the Model See the Disease?
Ontology-Based Auditing of Concept Explanations for Crop Disease Classifiers*
(ESWC 2027, In-Use track, under review).

![Motivation: a concept explanation shows what a classifier responds to for a disease, the ontology states what the disease shows, and ontoaudit checks whether the two agree](docs/images/motivation.png)

*(a) A concept explanation can show that a classifier responds to the symptoms of other
diseases, while the ontology states what the disease shows; whether the two agree is
rarely checked. (b) ontoaudit turns this check into SHACL validation and one assessment
per disease and layer. (c) The four user groups and their questions.*

The workflow in short:

```
TCAV table (CSV) ─┬─► 0 propose binding (reviewable) ─► 1 read expectations ─► 2 map names ─► 3 explanations in RDF
OWL ontology ─────┘   ─► 4 SHACL shapes ─► 5 validate + assess ─► 6 knowledge graph ─► 7 SPARQL CQ1–CQ16
image provenance (optional) ─────────────────────────────────────────────────────────────► 3 explanations in RDF
```

## Installation

Python 3.10 or newer.

```bash
git clone https://github.com/jihenAM/Ontoaudit.git
cd Ontoaudit
pip install -r requirements.txt
```

## RiceDO

RiceDO (Jearanaiwongkul et al.) is published without a licence, so it is not
included in this repository. Download it before running the rice use case:

1. **RiceDO v1.2** (used in the paper): open
   [AgroPortal, RICEDO](https://agroportal.lirmm.fr/ontologies/RICEDO), download
   the OWL file of the latest submission (version IRI
   `http://www.ait.ac.th/riceman/RiceDO/v1.2`) and save it as
   `ontologies/RiceDO_v1.2.owl`.
2. **RiceDO v1.1** (optional; used in the paper to show that tungro becomes
   consistent when Discoloration is expected): save it as
   `ontologies/RiceDO_v1.1.owl` (ontology IRI
   `http://www.semanticweb.org/ontologies/RiceDO/v1.1`). RiceDO Version 2 is also
   archived on IEEE DataPort, DOI
   [10.21227/5ndq-4222](https://doi.org/10.21227/5ndq-4222).

Check the downloaded file with
`grep -m1 "owl:Ontology" ontologies/RiceDO_v1.2.owl`. Without RiceDO, the tomato
use case and all tests that do not need it still run; the others are skipped.

## Reproducing the two use cases of the paper

```bash
bash scripts/run_rice.sh      # Section 5: rice with RiceDO v1.2
bash scripts/run_tomato.sh    # Section 6: tomato with the extended TomatoDCO
```

| Use case | Explanations | Outcomes | Knowledge graph |
|---|---|---|---|
| Rice, RiceDO v1.2 | 12 (4 classes × 3 layers), 204 TCAV tests | 5 consistent, 4 mixed, 3 incomplete | 17,356 triples |
| Tomato, TomatoDCO | 27 (9 diseases × 3 layers), 837 TCAV tests | 22 mixed, 4 consistent, 1 suspicious | 18,403 triples |

Both scripts use the reviewed bindings in `bindings/`. To let ontoaudit propose
the binding instead, run `BINDING=auto bash scripts/run_rice.sh`; the proposed
binding is written to `out/rice/proposed_binding.yaml` and gives the same
assessments.

The rice script also uses `examples/rice/class_mapping.csv`, which links the four
class names (e.g. `Blast`) to their RiceDO classes (`RiceBlastFungalDisease`). These
links were proposed by the optional substring rule and confirmed by hand. To
reproduce them, run without `--mapping` and with `--loose-matching`:

```bash
python -m ontoaudit.cli --tcav examples/rice/tcav_rice.csv \
    --ontology ontologies/RiceDO_v1.2.owl --binding auto --loose-matching --out out/rice_auto
```

## Using ontoaudit with your own model and ontology

```bash
python -m ontoaudit.cli --tcav my_tcav.csv --ontology my_ontology.owl --binding auto --out out/
```

1. **TCAV table.** One row per class, concept and layer with the columns
   `model,class,concept,layer,mean,p_value`; optional: `family_file`
   (color/shape/texture, …), `random_mean`, `std`, `n_concept_runs`,
   `n_random_runs`, `cav_accuracy`. `ontoaudit/prepare_tcav.py` builds this
   table from the summary and run files of the TCAV implementation we used.
2. **Binding.** `--binding auto` proposes it from the ontology's structure and the
   names in the TCAV table, and marks uncertain lines with `REVIEW`. Check
   `out/proposed_binding.yaml`, correct it if needed and pass it with
   `--binding file.yaml` in later runs.
3. **Name mapping.** Check `out/mapping.csv` (rows with `review = yes`), correct
   it and pass it with `--mapping out/mapping.csv`. Names that match no class are
   reported, not guessed.
4. **Optional inputs:** `--confusion` (per-class recall, CQ7),
   `--concept-provenance`, `--concept-images` and `--split` (image provenance,
   CQ11, CQ15).

By default, the feature kinds are symptom, shape and colour; symptoms and shapes
decide the outcome, colours are reported separately. A binding can add other
kinds (e.g. `hasBorder`) with a role `decisive` or `informative`; see
`docs/generalisation.md` and the test ontology in `tests/other_domain/`.

## Outputs

| File | Content |
|---|---|
| `summary.csv` | one assessment per model, class and layer: outcome, alignment, colour alignment, own and foreign concepts |
| `knowledge_graph.ttl` | explanations, expectations, mappings, SHACL report, assessments and PROV-O provenance |
| `shapes.ttl`, `validation_report.ttl` | the generated SHACL shapes and the pySHACL report |
| `mapping.csv` | how each TCAV name was linked to the ontology, and by which rule |
| `queries/cq*.csv` | answers to the 16 competency questions |
| `audit.pdf` | overview figure of the assessments |
| `ontology_notes.txt` | what was read from the ontology, and its gaps |

## Competency questions

The queries are in `ontoaudit/queries/` and run with any SPARQL engine on
`knowledge_graph.ttl`. Every audit runs all 16 queries for all diseases, layers
and models. The queries are templates: to answer them for one disease, layer or
model, bind their variables with `--bind`:

```bash
python -m ontoaudit.query out/tomato/knowledge_graph.ttl out/early_blight_mixed8 \
    --bind disease=Early_blight --bind layer=mixed8      # all CQs for one explanation
python -m ontoaudit.query out/rice/knowledge_graph.ttl out/blast --bind disease=Blast --cq cq1 --cq cq5
```

Values can be the names used in the TCAV table (`Blast`), ontology labels or local
names; ontoaudit inserts them as a `VALUES` block. Queries that do not use a
variable, or that aggregate over it (e.g. CQ2, "at every layer", and the counts
of CQ10 and CQ12), run unchanged.


| CQ | Question |
|---|---|
| CQ1 | For each disease, layer and decisive kind: is the explanation positively sensitive to the disease's own feature? |
| CQ2 | Which explanations respond, at every layer, to a feature of another disease? |
| CQ3 | Which pairs of diseases respond to each other's features? |
| CQ4 | Mean alignment per disease category, using the ontology's class hierarchy |
| CQ5 | All SHACL violations |
| CQ6 | Which expected features are never used for their own disease? |
| CQ7 | Alignment of each disease next to the model's recall |
| CQ8 | Which model, TCAV run, audit run and ontology produced each assessment? |
| CQ9 | Where is an explanation significantly below random for its own feature? |
| CQ10 | How much evidence is above random, below random or not significant? |
| CQ11 | Were the concept images of each positive sensitivity made from the target disease? |
| CQ12 | Agreement with the ontology by concept-image source (own-class, other-class or class-independent images) |
| CQ13 | Which expectation groups are matched completely? |
| CQ14 | How was each name linked to the ontology, and which links need review? |
| CQ15 | Layer and data splits of the concept images behind each positive sensitivity, and any overlap with the test images used for TCAV |
| CQ16 | Where can the ontology not support a check (unchecked, undefined, no match)? |

## Repository layout

```
ontoaudit/            the tool (CLI, binding proposer, mapping, RDF, SHACL, KG, queries)
bindings/             reviewed bindings for RiceDO and TomatoDCO
ontologies/           TomatoDCO extended with leaf-outline shapes (put RiceDO here, see above)
examples/rice/        TCAV table, renamed-concept table, class mapping, confusion matrix,
                      concept-image provenance and data split of the rice use case
examples/tomato/      TCAV table of the tomato use case
vocabulary.ttl        the ontoaudit vocabulary (oa:)
tests/                tests, incl. a wheat test ontology and an invented skin-lesion ontology
docs/                 design notes
scripts/              one script per use case
```

Run the tests with `python -m pytest tests` (13 tests; 6 of them need RiceDO and
are skipped without it).

## Data and ontologies

The image datasets are not included; the CSV files refer to their file names.

- Rice images: Sethy et al., *Rice Leaf Disease Image Samples*, Mendeley Data, 2020.
- Rice lesion masks: RiceSeg.
- Tomato images: PlantVillage (Hughes and Salathé, 2015).
- RiceDO: Jearanaiwongkul et al.; not included, see the section "RiceDO" above.
- TomatoDCO: from our earlier work (ESWC 2024), extended here with one
  leaf-outline shape class per disease (e.g. `LeafOutline_EarlyBlight`).

## Vocabulary

Terms use the namespace `https://w3id.org/ontoaudit#` (prefix `oa:`), defined in
`vocabulary.ttl`. The w3id.org redirect is being registered.

## Citation

See `CITATION.cff`. Please cite the paper once it is published.

## License

The code is released under the MIT License (see `LICENSE`). The ontologies and
datasets keep the licences of their original authors.
