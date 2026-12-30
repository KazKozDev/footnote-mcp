#!/usr/bin/env bash
# Run a saved search experiment from the checkout.
set -euo pipefail
cd "$(dirname "$0")/.."
case "${1:-}" in
    --help|-h|"")
        echo "Usage: benchmarks/run.sh PRESET [--dry-run]"
        echo "Presets: balanced-gate entity-table-pilot provenance-pilot scope-phrase-pilot task239-single-rule task325-extraction-diag task435-ready-gate task648-extraction-diag task704-post-unit baseline comparison"
        exit 0 ;;
esac
if [[ $# -gt 2 || ( $# -eq 2 && $2 != --dry-run ) ]]; then
    echo "Expected PRESET [--dry-run]" >&2
    exit 2
fi
if [[ -f .env && ${2:-} != --dry-run ]]; then
    set -a
    source .env
    set +a
fi
common=(
    --model qwen3.5:cloud --judge-model qwen3.5:cloud --provider auto+marginalia
    --json-retries 2 --model-timeout 60 --research-timeout 300
    --task-timeout 360 --max-iterations 4 --initial-fetch 8
    --fetch-growth 4 --max-fetch 28 --initial-chunks 8
    --chunk-growth 8 --max-chunks 96 --max-structured-files 6
    --max-structured-rows 120 --max-extraction-context-chars 24000 --stall-limit 2
    --entailment-backend heuristic
)

case "$1" in
    balanced-gate)
        output=benchmarks/results/pilot-provenance-v3-balanced-gate-2026-08-05
        args=(--suites deepsearchqa --deepsearchqa-ids 435 239 666 138 620 691 88 313 292 763 "${common[@]}") ;;
    entity-table-pilot)
        output=benchmarks/results/pilot-entity-table-v4-2026-08-05
        export FOOTNOTE_BRAVE_COOLDOWN_SECONDS=300
        export FOOTNOTE_DDG_COOLDOWN_SECONDS=120
        args=(--suites deepsearchqa --deepsearchqa-limit 10 --seed 43 "${common[@]}" --max-extraction-context-chars 16000) ;;
    provenance-pilot)
        output=benchmarks/results/pilot-provenance-v3-2026-08-05
        export FOOTNOTE_BRAVE_COOLDOWN_SECONDS=300
        export FOOTNOTE_DDG_COOLDOWN_SECONDS=120
        args=(--suites deepsearchqa --deepsearchqa-limit 10 --seed 43 "${common[@]}" --max-extraction-context-chars 16000) ;;
    scope-phrase-pilot)
        output=benchmarks/results/pilot-scope-phrase-v5-2026-08-05
        export FOOTNOTE_BRAVE_COOLDOWN_SECONDS=300
        export FOOTNOTE_DDG_COOLDOWN_SECONDS=120
        args=(--suites deepsearchqa --deepsearchqa-limit 10 --seed 43 "${common[@]}" --max-extraction-context-chars 16000) ;;
    task239-single-rule)
        output=benchmarks/results/pilot-provenance-v3-task239-single-rule-2026-08-05
        args=(--suites deepsearchqa --deepsearchqa-ids 239 "${common[@]}") ;;
    task325-extraction-diag)
        output=benchmarks/results/diag-task325-extraction-2026-08-05
        export FOOTNOTE_EXTRACTION_DUMP="$output"/extraction.jsonl
        args=(--suites deepsearchqa --deepsearchqa-ids 325 "${common[@]}") ;;
    task435-ready-gate)
        output=benchmarks/results/pilot-provenance-v3-task435-ready-gate-2026-08-05
        args=(--suites deepsearchqa --deepsearchqa-ids 435 "${common[@]}") ;;
    task648-extraction-diag)
        output=benchmarks/results/diag-task648-extraction-2026-08-05
        export FOOTNOTE_EXTRACTION_DUMP="$output"/extraction.jsonl
        args=(--suites deepsearchqa --deepsearchqa-ids 648 "${common[@]}") ;;
    task704-post-unit)
        output=benchmarks/results/pilot-provenance-v3-task704-post-unit-2026-08-05
        args=(--suites deepsearchqa --deepsearchqa-ids 704 "${common[@]}" --chunk-growth 4 --max-chunks 24 --max-extraction-context-chars 16000) ;;
    baseline)
        output=benchmarks/results/pilot-2026-08-05
        export FOOTNOTE_BRAVE_COOLDOWN_SECONDS=0
        export FOOTNOTE_DDG_COOLDOWN_SECONDS=0
        args=(--browsecomp-limit 100 --deepsearchqa-limit 150 --livebrowsecomp-limit 50 --model qwen3.5:cloud --judge-model qwen3.5:cloud --provider auto --json-retries 0) ;;
    comparison)
        output=benchmarks/results/comparison-auto-marginalia-2026-08-05
        export FOOTNOTE_BRAVE_COOLDOWN_SECONDS=300
        export FOOTNOTE_DDG_COOLDOWN_SECONDS=120
        args=(--browsecomp-limit 100 --deepsearchqa-limit 150 --livebrowsecomp-limit 50 "${common[@]}" --research-timeout 240 --max-extraction-context-chars 16000) ;;
    *) echo "Unknown preset: $1" >&2; exit 2 ;;
esac

cmd=(.venv/bin/python benchmarks/run_search_benchmarks.py "${args[@]}" --output-dir "$output")
if [[ ${2:-} == --dry-run ]]; then
    printf '%q ' "${cmd[@]}"
    printf '\n'
    exit 0
fi
if [[ $1 == comparison ]]; then
    while pgrep -f 'benchmarks/run_search_benchmarks.py.*pilot-2026-08-05' >/dev/null; do
        echo "Waiting for the baseline run to finish..."
        sleep 30
    done
fi
mkdir -p "$output"
"${cmd[@]}" 2>&1 | tee -a "$output/run.log"
