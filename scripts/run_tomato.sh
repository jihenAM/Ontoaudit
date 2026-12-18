#!/usr/bin/env bash
# Use case 2 (paper Section 6): tomato with the extended TomatoDCO.
# Expected: 27 assessments (22 mixed, 4 consistent, 1 suspicious), 18,403 triples.
set -euo pipefail
cd "$(dirname "$0")/.."
BINDING=${BINDING:-bindings/tomatodco.yaml}   # BINDING=auto proposes the binding instead
python -m ontoaudit.cli \
  --tcav examples/tomato/tcav_tomato.csv \
  --ontology ontologies/TomatoDCO_leafoutline.owl \
  --binding "$BINDING" \
  --infer-provenance-2024 \
  --out "${1:-out/tomato}"
