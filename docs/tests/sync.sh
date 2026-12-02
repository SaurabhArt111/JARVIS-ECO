#!/bin/bash
# Copies the shared test tables into JARVIS-Android's test resources and regenerates the cross-language vectors from the Python side.
# Run after changing docs/tests/*.json, Backend/link/crypto.py or the note format. Then run both test suites.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
RES="$ROOT/JARVIS-Android/core/src/test/resources"
mkdir -p "$RES"
cp "$HERE/brain_cases.json" "$HERE/handoff_cases.json" "$HERE/followup_cases.json" "$HERE/location-vectors.json" "$HERE/ear-vectors.json" "$RES/"
cd "$ROOT/JARVIS-Desktop"
python3 tests/make_link_vectors.py
python3 tests/make_brain_vectors.py
echo "synced. Now: (cd JARVIS-Android && tools/offline-verify/build_core.sh) and (cd JARVIS-Desktop && python -m pytest tests)"
