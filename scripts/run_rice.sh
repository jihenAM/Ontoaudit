#!/usr/bin/env bash
# Use case 1 (paper Section 5): rice with RiceDO v1.2.
# Expected: 12 assessments (5 consistent, 4 mixed, 3 incomplete), 17,356 triples.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ ! -f ontologies/RiceDO_v1.2.owl ]; then
  echo "ontologies/RiceDO_v1.2.owl not found."
  echo "RiceDO is not redistributed here. Download it from AgroPortal:"
  echo "  https://agroportal.lirmm.fr/ontologies/RICEDO"
  echo "and save it as ontologies/RiceDO_v1.2.owl (see README, section 'RiceDO')."
  exit 1
fi
BINDING=${BINDING:-bindings/ricedo.yaml}   # BINDING=auto proposes the binding instead
python -m ontoaudit.cli \
  --tcav examples/rice/tcav_rice.csv \
  --ontology ontologies/RiceDO_v1.2.owl \
  --binding "$BINDING" \
  --mapping examples/rice/class_mapping.csv \
  --concept-provenance examples/rice/concept_provenance.csv \
  --concept-images examples/rice/concept_images.csv \
  --split examples/rice/split.csv \
  --confusion examples/rice/confusion_matrix.csv \
  --architecture InceptionV3 \
  --out "${1:-out/rice}"
