# Generalising ontoaudit to any symptom / shape / colour ontology

**Goal.** Any OWL ontology that describes plant diseases with symptom, shape and
colour properties can be plugged in, and TCAV concepts are mapped to it with as
little manual work as possible. TomatoDCO must give exactly the same results as
before; RiceDO must work without editing RiceDO itself.

**Result in one line.** One small YAML binding per ontology. The code now reads
both `equivalentClass` and `subClassOf` definitions, including nested groups like
RiceDO's `abnormalityGroup`. Concept mapping is proposed automatically and every
mapping is recorded with its provenance. TomatoDCO output is unchanged
(22 mixed / 4 consistent / 1 suspicious, identical summary.csv, 128 SHACL results).

---

## Why the old version did not generalise

The old version made four assumptions that are true for TomatoDCO and false for
RiceDO.

| Assumption in the old code | TomatoDCO | RiceDO |
|---|---|---|
| Diseases are defined with `owl:equivalentClass` | yes, 9/9 | v1.2: 0 of 18 rice diseases (all `rdfs:subClassOf`) |
| The feature restrictions sit at the top of the definition | yes | no: they sit inside `abnormalityGroup some ( … )` |
| A symptom is always the filler of `hasSymptom` | yes | no: lesion types such as `SpotOnLeaf` appear as named classes inside a group |
| Feature properties are exactly `hasSymptom`, `hasShape`, `hasColor` | yes | v1.2 adds `hasShapeOfSymptomAbnormality`, `hasShapeOfPlantPartAbnormality` |
| Concept family comes from the folder name (`colorX`, `shapeX`) | worked by convention | not guaranteed |
| Messages say "TomatoDCO" | — | wrong ontology name |

Here is what RiceDO v1.2 says about brown spot (read by the new code):

```
RiceBrownSpotFungalDisease ⊑ RiceFungalDisease
  ⊑ abnormalityGroup some (SpotOnLeaf and hasColor some LightYellow and hasShape some Halo and hasGrowthStage some Tillering)
  ⊑ abnormalityGroup some (SpotOnLeaf and hasColor some (Brown and BrownishYellow) and hasGrowthStage some Transplanting)
  ⊑ abnormalityGroup some (SpotOnLeaf and hasColor some (Brown and DarkBrown and Gray)
                            and hasShape some (Circular and Oval) and hasGrowthStage some Tillering)
```

The old reader found nothing in it.

---

## Design: three ideas

1. **Feature kinds, not property names.** The tool reasons about three kinds:
   symptom, shape and colour. Their internal keys stay `hasSymptom`, `hasShape`
   and `hasColor`, so all existing queries, columns and KG literals stay valid. A
   binding binds each kind to the ontology's own properties and root classes.
2. **One recursive reader for OWL class expressions.** It reads `intersectionOf`,
   `unionOf` and `someValuesFrom` at any depth. The filler of a non-feature
   property, such as `abnormalityGroup`, becomes an *expectation group*.
3. **The flat expectation is the union of the groups.** All existing checks
   (Incomplete, Other, UnexpectedColor, assessments, alignment) run on the flat
   expectation, as before. The groups add one extra, optional check ("is any
   group covered completely?").

For TomatoDCO every disease has exactly one group: its equivalentClass
definition. So ideas 2 and 3 reduce to the old behaviour, and that is why the
tomato numbers do not move.

---

## Step by step: what changed

Each step lists what changed, why, and how it was checked (done-criterion).

### Step 1. Ontology binding — `bindings/*.yaml`, `OntologyBinding` in `ontology.py`

**What.** A YAML file per ontology:

```yaml
# bindings/ricedo.yaml
name: RiceDO
features:
  hasSymptom: {properties: [hasSymptom], roots: [SymptomAbnormality, Symptom, SymptomCharacteristic]}
  hasShape:   {properties: [hasShape],   roots: [ShapeAbnormality, Shape]}
  hasColor:   {properties: [hasColor],   roots: [ColorAbnormality, Color]}
group_properties: [abnormalityGroup]
disease_root: [RiceDisease, PlantDisease]   # v1.2, v1.1
axioms: [equivalentClass, subClassOf]
conjunction_in_filler: or      # 'hasColor some (Brown and DarkBrown)' means Brown OR DarkBrown
min_groups_for_group_check: 2
```

| Field | Meaning | Default when omitted |
|---|---|---|
| `name` | ontology name used in SHACL messages and reports | `rdfs:label` of the ontology, else the file name |
| `features.<kind>.properties` | properties read as this kind | auto-detected by local name: `hasSymptom`, `hasShape*`, `hasColor`/`hasColour` |
| `features.<kind>.roots` | extra root classes whose subclasses are concepts of this kind | the `rdfs:range` of the properties |
| `group_properties` | properties whose anonymous filler is a group | any property with an anonymous filler |
| `disease_root` | only subclasses of this class are diseases (the first name found is used) | every class with feature restrictions |
| `axioms` | which axioms to read | both |
| `conjunction_in_filler` | records how `A and B` inside a feature filler is read: as alternatives (`or`, the only supported value) | `or` |
| `min_groups_for_group_check` | build the group SHACL check only when a disease has at least this many groups | 2 |
| `strip_prefixes` | prefixes to remove from concept names when mapping | `color, colour, shape, texture` |

Sub-properties inherit the kind of their super-property (`rdfs:subPropertyOf`).
A binding may list root names for several ontology versions; names that are not
in the loaded file are ignored. RiceDO v1.1 says `Symptom`, v1.2 says
`SymptomAbnormality`, so one binding serves both.

**Why a binding and not edits to the ontology.** RiceDO is a third-party
ontology. Editing it would make our results depend on a private fork. The
binding is a small, reviewable statement of how we *read* the ontology, and it is
saved with every run (Step 6).

**Done.** TomatoDCO read with the binding and by auto-detection gives identical
expectations for all 9 diseases (`test_tomato_binding_equals_auto`).

### Step 2. Reading disease definitions — `Ontology._walk`, `_read_definitions`

**What.** For every class with an `equivalentClass` or `subClassOf` axiom whose
expression is not a plain named class, the walker:

- `intersectionOf` (A and B): walks each part into the same group.
- `unionOf` (A or B): walks each alternative into the same group.
- `P some F` with P a feature property: adds the named classes in F to the group
  under P's kind. Unions and conjunctions are both read as alternatives
  (`conjunction_in_filler: or`, recorded in the binding and reported).
- `P some ( … )` with P a group property: opens a **new group** and walks the
  filler into it.
- A named class X inside a group: if X lies under a feature root, it is added to
  the group under that kind. Example: `SpotOnLeaf ⊑ SymptomCharacteristic`, so
  SpotOnLeaf becomes a symptom. At top level, any other named class becomes the
  parent (`TomatoFungalDisease`).
- Everything else is ignored, for example `hasGrowthStage`, `hasSymptomAt`,
  `hasTransmission`, `hasCarrier`.

Three safety rules:

- A class that is itself under a feature root is a concept, not a disease. In
  RiceDO v1.2, `SpotOnLeaf ≡ hasSymptom some Spot and hasSymptomAt some Leaf`
  must not become a disease.
- A filler that is a root or a superclass of a root is too generic and is
  dropped with a note. In RiceDO, `SymptomCharacteristic ⊑ hasSymptom some
  Abnormality` would otherwise allow every concept.
- The asserted fillers are expanded with their subclasses, as before, to give the
  expected set.

Each disease now carries `groups = [{axiom, features: {kind: fillers}}]` besides
the flat `asserted` and `expected` dictionaries.

**What it reads.**

| | diseases | from equivalentClass | from subClassOf only | groups | diseases with no shape expectation |
|---|---|---|---|---|---|
| TomatoDCO (leaf outline) | 9 | 9 | 0 | 9 | 0 |
| RiceDO v1.2 + binding | 18 | 0 | 18 | 85 | 12 of 18 |
| RiceDO v1.1 + binding | 23 | 0 | 23 | 97 | (see ontology_notes.txt) |

**Done.** Brown spot in RiceDO v1.2 has 3 groups:
- symptom {SpotOnLeaf}
- colour ⊇ {Brown, DarkBrown, Gray}
- shape {Circular, Oval, Halo}

SpotOnLeaf is a symptom and is not a disease (`test_rice_groups`).

### Step 3. Concept family from the ontology — `Ontology.family_of`, `all_concepts`

**What.** The family of a concept (symptom, shape or colour) is now the kind
under which the *mapped ontology class* falls: below a root of that kind, or used
as a filler of that kind in some disease. It no longer depends on folder names.
If a class could belong to two kinds, it keeps the first, in the order symptom,
shape, colour.

**Why.** Bonferroni correction is applied *within* a family, and the assessment
separates symptom/shape evidence from colour evidence. Both must follow the
ontology, not the naming habits of whoever made the concept folders.

**Done.** On the tomato table, families are identical to before (the
evidence-status table per family is unchanged: colour 89/73/189, shape 49/41/153,
symptom 43/51/149).

### Step 4. Concept mapping proposer — `mapping.py`

**What.** Each TCAV concept or class name is matched to an ontology class. The
first rule that matches wins:

| Rule | Example | Score | Review |
|---|---|---|---|
| manual (your mapping.csv) | anything | 1.0 | no |
| exact normalised local name | `BacterialSpotsOnLeaf` → BacterialSpotsOnLeaf | 1.0 | no |
| label (`rdfs:label`, `skos:prefLabel`/`altLabel`) | `brown spot` → class with that label | 1.0 | no |
| stripped, family-confirmed | `colorDarkBrown` → DarkBrown (folder family *color*) | 0.98 | no |
| stripped | prefixes removed on both sides (`strip_prefixes` in the binding), e.g. `shapeLeafMold` → LeafOutline_LeafMold; no family column | 0.95 | yes |
| none | `texture_porous`; add it to the manual file | 0 | yes |

Two looser rules exist but are **off by default** (`--loose-matching`), because a
wrong automatic link is worse than an unmatched name:

| Rule | Example | Score | Review |
|---|---|---|---|
| contains (unique) | `Brownspot` → RiceBrownSpotFungalDisease | 0.9 | yes |
| fuzzy (difflib ≥ 0.85) | small spelling differences | ratio | yes |

If the TCAV table has a family column (`family_file`), candidates are restricted
to that kind. This is what maps `shapeBacterialSpot` to the leaf-outline class
instead of the symptom class `BacterialSpotsOnLeaf`.

`mapping.csv` now has the columns `kind, name, iri, method, score, review`. Old
three-column files still load as manual mappings.

**Done.**
- With the TomatoDCO binding (which lists `LeafOutline` as a prefix) and no
  mapping file, the proposer reproduces all 31 hand-made TomatoDCO concept
  mappings and the 9 class mappings, and the run gives 22/4/1 again.
- For the synthetic rice table, 14 of 15 concepts are matched by a
  family-confirmed rule; `texture_porous` has no match, as intended. The 4
  rice class names come from the class rows of `concept_mapping.csv`, which
  `make_rice_concepts.py` writes.

### Step 5. SHACL shapes — `shapes.py`

**What changed.**

1. **Messages use the ontology name.** For example: "…a symptom that RiceDO
   assigns to another disease, not RiceBlastFungalDisease."
2. **New check `oa:UncheckedFeature` (Info).** The explanation is positively
   sensitive to a symptom, shape or colour concept, but the ontology defines no
   expectation of that kind for this disease.
   - Example: RiceDO gives bacterial blight no shape, so sensitivity to `Eye` (a
     blast shape) cannot be judged.
   - Before, this was silent. Now it is reported, because "the ontology cannot
     check this" is itself a finding.
3. **New check `oa:NoCompleteGroup` (Info).** It is built only for diseases with
   at least `min_groups_for_group_check` groups.
   - The check is an `sh:or` over the groups. Each alternative is an `sh:and` of
     qualified value shapes, one per feature kind in the group.
   - It reads: "the explanation is positive for symptom AND colour AND shape of at
     least one group".
   - It lives in a separate node shape, `oa:GroupShape_<Disease>`, with its own
     severity and category.

All existing checks are unchanged. They run on the flat expectation, so for
TomatoDCO the shapes graph produces the same 128 validation results as before.

### Step 6. Assessment and summary — `validate.py`

1. **Alignment counts only checked kinds.** The denominator includes only the
   feature kinds that the ontology defines for the disease. A shape concept no
   longer lowers alignment for a disease that has no shape definition. For
   TomatoDCO every disease has both, so nothing changes.
2. **New column `complete_group_matched`.** It is True if some group with two or
   more kinds is fully covered by positive concepts. For TomatoDCO this means own
   symptom + own shape + an allowed colour at once: 5 of 27 class-level explanations.
3. **New column `unchecked_feature`.**

The status rules are not changed.

### Step 7. Knowledge graph — `kg.py`, `vocabulary.ttl`, two new queries

New nodes:

| Node | Triples | Purpose |
|---|---|---|
| `oa:ExpectationGroup` (for diseases with ≥ 2 groups) | `oa:forDisease`, `oa:fromAxiom`, `oa:expectsSymptom/Shape/Color` | keeps "which features occur together" queryable |
| `oa:ConceptMapping` (one per concept and class name) | `oa:sourceName`, `oa:nameKind`, `oa:mappedTo`, `oa:mappingMethod`, `oa:mappingScore`, `oa:needsReview`, `prov:wasGeneratedBy ex:run_mapping` | mapping provenance: every link to the ontology says how it was made |
| `oa:MappingRun` (`prov:Activity`) | `prov:used ex:ontology` | the mapping step in the PROV chain |
| ontology binding on `ex:ontology` | `oa:bindingName`, `oa:featureBinding` → (`oa:featureKind`, `oa:property`), `oa:featureRoot` → (`oa:featureKind`, `oa:rootClass`) | the run records how the ontology was read |
| `oa:completeGroupMatched` on each assessment | boolean | group coverage |

The flat `oa:expectsSymptom/Shape/Color` links are kept, so CQ1–CQ12 run
unchanged. Two queries are added:
- **CQ13 (complete groups):** which expectation groups each binding covers
  completely.
- **CQ14 (mappings to review):** every concept link with its method and score,
  weakest first.

Size for the InceptionV3 tomato run: 16,603 → 16,961 triples in memory (+358:
mapping provenance ≈ 320, binding 19, group flags 27). There are no
ExpectationGroup nodes for tomato, because each disease has one group.

### Step 8. Files moved and tests

- Ontologies are now in `ontologies/`:
  - `TomatoDCO_leafoutline.owl`
  - `RiceDO_v1.2.owl` (AIT RiceMan namespace)
  - `RiceDO_v1.1.owl`
- `tests/test_generalisation.py` has five checks, all passing:
  1. Tomato binding = auto-detection.
  2. RiceDO groups.
  3. Tomato mapping without a manual file.
  4. Tomato end to end = 22/4/1.
  5. Rice end to end on synthetic data.
- `tests/make_synthetic_rice.py` makes a **synthetic** rice TCAV table: 4 Sethy
  classes, 15 concepts, 3 layers, with planted patterns. No rice model was
  probed. These numbers test the code path only and must not be reported as
  results.

Synthetic rice run (RiceDO v1.2), planted pattern → what the tool reports:

| Class | Planted | Reported |
|---|---|---|
| Brownspot | SpotOnLeaf + Brown + Oval | consistent, alignment 1.0, complete group (CQ13: groups 2 and 3) |
| Blast | own SpotOnLeaf + Eye + Gray, plus PimpleOnLeaf (bacterial blight's) | mixed, alignment 0.67, OtherSymptom = PimpleOnLeaf |
| Bacterial blight | Eye (blast shape) + Yellow | incomplete; UncheckedFeature = shapeEye (RiceDO has no shape for it) |
| Tungro | Yellow + unmapped texture; nothing at mixed8 | incomplete / uninformative at mixed8; NoDomainMatch = texture_porous |

---

## How to add a new ontology (checklist)

1. **Copy a binding.** Start from `bindings/ricedo.yaml` if diseases use nested
   groups, otherwise from `bindings/tomatodco.yaml`.
   *Done when:* the file names the ontology.
2. **Run once without `--mapping`.** Read `ontology_notes.txt`.
   *Done when:* the binding report lists the right properties and roots, the
   number of diseases matches the ontology, and no generic-filler notes surprise
   you.
3. **Fix the binding if needed.** Common fixes: add a lesion-type root, set
   `disease_root`, add a sub-property.
   *Done when:* a known disease (e.g. brown spot) shows the expected groups.
4. **Review `mapping.csv`.** Check every row with `review = yes`, set wrong ones
   by hand, then rerun with `--mapping out/mapping.csv`.
   *Done when:* CQ14 shows no unreviewed rows you disagree with.
5. **Read the coverage lines** ("12/18 diseases have no hasShape expectation").
   These are limits of the ontology, not of the model. Mention them in the paper.

---

## What is still limited (honest list)

- **Auto-detection is a starting point, not a guarantee.**
  - TomatoDCO works without a binding.
  - RiceDO v1.2 without a binding misses the lesion types (SpotOnLeaf is under
    SymptomCharacteristic, not under the range of `hasSymptom`), and reads 35
    "diseases" instead of 18.
  - Always check the binding report.
- **Context properties are ignored:** growth stage, plant part, distribution,
  transmission. TCAV on single leaf images cannot test them. If concepts were
  ever made per plant part, `hasSymptomAt` could become a fourth kind.
- **`conjunction_in_filler: or` is an interpretation.** RiceDO's `hasColor some
  (Brown and DarkBrown)` is unsatisfiable if read literally, if the colours are
  disjoint. We read it as alternatives and say so in every report. The cleaner fix
  is upstream (unionOf in RiceDO); worth telling the RiceDO authors.
- **The group check is Info only** and does not change the assessment. Whether "all
  features of one group at once" should count as stronger evidence is a design
  question for the paper, not something the code should decide quietly.
- **Rice has not been run on real data.** The remaining work: concept images
  from RiceSeg masks (route B), a trained rice model, then TCAV.
