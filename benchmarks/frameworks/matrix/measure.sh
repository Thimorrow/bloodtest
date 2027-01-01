#!/usr/bin/env bash
# Measure a single build. Do not mix per-case logs from different builds.
set -euo pipefail
cd "$(dirname "$0")"
here=$PWD
root=$(git rev-parse --show-toplevel)
export PYTHONPATH="$here:$here/.."
: "${D:?set D to the prepared data directory}"
D=$(realpath "$D")
export D
for name in all-cases all-flows snapshots originals controls; do
    if [[ -e "$D/$name" ]]; then echo "Already measured in $D/$name" >&2; exit 2; fi
done
(cd "$root" && sha256sum --check "$D/binaries")
common=(--sources "$D/upstream" --runners "$D/runners" --tools "$D/tools")
python3 ../compare.py "${common[@]}" --output "$D/originals" > "$D/logs/originals"
python3 ../compare.py "${common[@]}" --output "$D/controls" --controls > "$D/logs/controls"
python3 check.py all-cases --limit 1 --jobs "${JOBS:-3}" > "$D/logs/all-cases"
python3 scenarios.py all-flows --jobs "${JOBS:-3}" > "$D/logs/all-flows"
python3 snapshots.py > "$D/logs/snap-final"
python3 admission.py > "$D/logs/admit-final"
(cd "$root/tests" && BLOODTEST_RUNNERS="$D/runners" python3 -m unittest -v \
    test_bloodjs_vitest_projects test_vite_selection test_bloodjs_framework_selection \
    test_bloodjs_ava_attempts test_bloodjs_expected_failure test_bloodjs_jest_bun_expect \
    test_bloodjs_node_test) > "$D/logs/regression" 2>&1
python3 audit.py > "$D/logs/audit-final"
python3 score.py | tee "$D/logs/score"
python3 publish.py
python3 verify.py | tee "$D/logs/verify"
node verify-ui.cjs | tee -a "$D/logs/verify"
python3 evidence.py
(cd "$root" && sha256sum --check "$D/binaries")
echo "Report: $D/outputs/matrix.html"
