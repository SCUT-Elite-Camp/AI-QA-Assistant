#!/bin/sh
set -eu

# Runtime data/weights are mounted; startup never reindexes documents.
if [ -z "${AGENT_API_KEY:-}" ]; then
    echo 'AGENT_API_KEY must be supplied at runtime.' >&2
    exit 1
fi
mkdir -p "$AI_QA_DATA_DIR" "$RESEARCH_DOCUMENTS_DIR" "$TOPICS_DATA_DIR" \
    "$ATTACHMENT_DATA_DIR" "$(dirname "$WEB_SQLITE_PATH")" \
    "$(dirname "$RESEARCH_DATABASE_PATH")" "$(dirname "$RESEARCH_CHECKPOINT_PATH")" \
    "$(dirname "$LOG_FILE")"
exec "$@"
