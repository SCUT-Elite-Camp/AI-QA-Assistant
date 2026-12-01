"""Summarize metadata-only Agent logs without models or a running backend."""
import argparse
import json
from pathlib import Path


def summarize(paths):
    turns, searches = {}, {}
    malformed = 0
    for path in paths:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if "RETRIEVAL_AUDIT " not in line:
                continue
            try:
                event = json.loads(line.split("RETRIEVAL_AUDIT ", 1)[1])
                trace = event["trace_id"]
                turn = turns.setdefault(trace, {"trace_id": trace, "question_hash": event.get("question_hash"),
                                               "search_ids": [], "binding_errors": []})
                if event["event"] == "qa_end":
                    turn.update({key: event.get(key) for key in ("status", "error_code", "evidence_count", "elapsed_ms")})
                if event["event"] == "answer_binding":
                    turn["binding_errors"].extend(event.get("errors", []))
                if event["event"] == "retrieval_stage":
                    sid = event["search_id"]
                    if sid not in turn["search_ids"]:
                        turn["search_ids"].append(sid)
                    search = searches.setdefault(sid, {"trace_id": trace, "search_id": sid, "stages": {}})
                    search["stages"][event["stage"]] = {
                        key: event.get(key) for key in ("row_count", "truncated", "label_status", "label_id", "metrics", "cache_hit")}
            except (ValueError, KeyError, TypeError):
                malformed += 1
    return {"turns": list(turns.values()), "searches": list(searches.values()),
            "malformed_records": malformed,
            "metric_note": "Metrics describe server-labelled positive anchors only. Null is not zero; no relevance is inferred from result counts or scores."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", nargs="+", help="Agent log files, including rotated files if needed")
    options = parser.parse_args()
    print(json.dumps(summarize(options.logs), indent=2, ensure_ascii=False))
