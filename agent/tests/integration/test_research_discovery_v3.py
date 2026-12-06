import json

import pytest

from agent.schemas.research import ResearchRequest, ResearchTask
from deep_research.execution import ResearchRuntimeService
from tests.integration.test_research_discovery import DiscoveryPlanner, approve


class TwoDirections(DiscoveryPlanner):
    def create_plan(self, request, manifest, **kwargs):
        plan = super().create_plan(request, manifest, **kwargs)
        return plan.model_copy(update={"tasks": [
            ResearchTask(task_id=key, question=f"Investigate {key}.", purpose="Compare behavior.",
                         source_ids=[key]) for key in ("alpha", "beta")
        ]})


@pytest.mark.parametrize("fault", ["forged", "overlong", "interrupted", "evidence_gap", "publish", "revise", "cancel", "source_change", "review_format", "review_restart", "outside_patch", "stale_review", "revoked", "scope_note_fallback", "rebind", "repair_disconnect", "batch_review", "budget_partial", "budget_window", "short_report", "budget_preflight"])
def test_v3_approved_job_reaches_bound_draft_with_local_retry(tmp_path, fault, monkeypatch):
    docs = tmp_path / "documents"
    docs.mkdir()
    facts = {"alpha": "Aurora preserves the original query.",
             "beta": "Birch retries once only if no results and a correction has been verified."}
    for key, fact in facts.items():
        (docs / f"{key}.json").write_text(json.dumps({"doc_id": key, "title": key, "content": fact}))
    calls = []
    publishing = fault in {"publish", "revise", "cancel", "source_change", "review_format", "review_restart", "outside_patch", "stale_review", "revoked", "rebind", "repair_disconnect", "batch_review", "budget_partial", "budget_window", "short_report"}
    omitted = "Birch retries once if no results."
    reviews = []
    repair_failures = []
    gap_reported = []
    window_stops = []

    class WorkerStopped(BaseException):
        pass

    class Model:
        def json(self, role, instructions, data):
            if role == "explorer":
                doc = data["task"]["source_ids"][0]
                if fault == "budget_partial" and doc == "beta":
                    from deep_research.model_budget import ResearchTokenBudgetExceeded
                    raise ResearchTokenBudgetExceeded("research_completion_budget_exceeded")
                if not data["originals"]:
                    if fault == "evidence_gap" and doc == "beta" and not gap_reported:
                        gap_reported.append(True)
                        return {"action": "finish", "findings": [], "gaps": [{
                            "description": "No original has been read.", "examined_evidence_ids": [],
                            "reason": "Read the assigned document first."}]}
                    if fault == "evidence_gap" and doc == "beta":
                        assert data["observations"][-1]["source_gap"]
                    return {"action": "read", "doc_id": doc, "locator": "line:1-1"}
                evidence, excerpt = next(iter(data["originals"].items()))
                finding = {
                    "local_key": doc, "fact": facts[doc], "conditions": (
                        ["No results and a verified correction are both required."] if doc == "beta" else []),
                    "kind": "direct", "supports": [{"evidence_id": evidence, "start": 0, "end": len(excerpt)}]
                }
                if fault == "rebind" and doc == "beta":
                    partial = {**finding, "local_key": "partial", "fact": "Birch retries.",
                               "supports": [{"evidence_id": evidence, "start": 0, "end": 18}]}
                    return {"action": "finish", "gaps": [], "findings": [finding, partial]}
                return {"action": "finish", "gaps": [], "findings": [finding]}
            if role == "reviewer":
                if fault == "budget_window" and not window_stops:
                    from deep_research.model_budget import ResearchTokenBudgetExceeded
                    window_stops.append(True)
                    raise ResearchTokenBudgetExceeded("research_cost_window_exceeded")
                reviews.append(data["target_id"])
                if fault == "batch_review" and "assertions" in data and "report" not in data:
                    return {"results": [{"assertion_id": key, "verdict": "supported", "reason": "Matches.",
                        "support_quote_ids": list(target["quotes"]), "issues": []}
                        for key, target in data["assertions"].items()]}
                if "quotes" in data:
                    if (fault == "rebind" and "Birch" in data["statement"]
                            and all("verified" not in row["quote"] for row in data["quotes"].values())):
                        return {"verdict": "unsupported", "reason": "Partial quote.", "support_quote_ids": [],
                            "issues": [{"local_key": "bind", "target_id": data["target_id"],
                                "block_ids": [data["block_id"]], "assertion_ids": [data["target_id"]],
                                "evidence_ids": [], "description": "Quote misses the verified correction.",
                                "suggested_action": "Bind the full original sentence.", "remedy": "rebind"}]}
                    return {"verdict": "supported", "reason": "The cited original supports the statement.",
                            "support_quote_ids": list(data["quotes"]), "issues": []}
                if fault in {"review_format", "review_restart"} and reviews.count("whole") == 1:
                    if fault == "review_restart":
                        raise WorkerStopped()
                    return {"checks": [], "issues": []}
                needs_fix = fault in {"revise", "outside_patch", "repair_disconnect"} and omitted in data["report"]
                issue = {"local_key": "missing-condition", "target_id": "whole",
                         "block_ids": [next((key for key, text in data["blocks"].items() if omitted in text), "")], "assertion_ids": [],
                         "evidence_ids": [], "description": "The verified correction condition is missing.",
                         "suggested_action": "Restore both conditions."}
                return {"checks": [{"check_id": key, "verdict": "issue" if needs_fix and key == "conditions" else "pass",
                                    "reason": "Checked.", "issue_keys": [issue["local_key"]] if needs_fix and key == "conditions" else []}
                                   for key in data["checks"]], "issues": [issue] if needs_fix else []}
            if role == "repair":
                if fault == "repair_disconnect" and not repair_failures:
                    from requests.exceptions import ChunkedEncodingError
                    repair_failures.append(True)
                    raise ChunkedEncodingError("Incomplete model response.")
                if fault == "rebind":
                    return {"finding_ids": [next(key for key, item in data["candidates"].items()
                                                 if any("verified" in quote for quote in item["quotes"]))]}
                findings = list(data["findings"].values())
                return {"replacements": [{"block_id": "999" if fault == "outside_patch" else next(iter(data["blocks"])), "replacement": {
                    "text": " ".join(item["fact"] for item in findings), "kind": "facts",
                    "assertions": [{"statement": item["fact"], "kind": "direct",
                                    "finding_ids": [item["finding_id"]]} for item in findings]}}]}
            assert role == "synthesis"
            section = data["section_to_write"]
            calls.append(section)
            if section == "summary" and calls.count(section) == 1 and fault != "evidence_gap" and not publishing:
                if fault == "interrupted":
                    raise WorkerStopped()
                if fault == "overlong":
                    return {"blocks": [{"text": "word " * 181, "kind": "scope_note", "assertions": []}]}
                return {"blocks": [{"text": "Invalid reference.", "kind": "facts",
                                    "assertions": [{"statement": "Invalid.", "finding_ids": ["forged"],
                                                    "kind": "direct"}]}]}
            if section == "limitations":
                if fault == "scope_note_fallback":
                    return {"blocks": [{"text": "word " * 181, "kind": "scope_note", "assertions": []}]}
                return {"blocks": [{"text": "This comparison covers the selected documents.",
                                    "kind": "scope_note", "assertions": []}]}
            findings = data["verified_findings"]
            assert all(set(finding) == {"finding_id", "fact", "conditions", "kind"} for finding in findings)
            if fault == "rebind":
                full = next(f for f in findings if f["fact"] == facts["beta"])
                partial = next(f for f in findings if f["fact"] == "Birch retries.")
                return {"blocks": [{"text": " ".join(facts.values()), "kind": "facts", "assertions": [
                    {"statement": f["fact"], "finding_ids": [
                        partial["finding_id"] if f is full and section == "analysis" else f["finding_id"]],
                     "kind": "direct"} for f in findings if f is not partial]}]}
            if fault == "short_report" and section == "summary":
                findings = findings[:1]
            if fault == "batch_review":
                block = {"text": " ".join(f["fact"] for f in findings), "kind": "facts",
                         "assertions": [{"statement": f["fact"], "finding_ids": [f["finding_id"]], "kind": "direct"}
                                        for f in findings]}
                return {"blocks": [block, block] if section == "analysis" else [block]}
            return {"blocks": [{"text": " ".join(omitted if fault in {"revise", "outside_patch", "repair_disconnect"} and section == "analysis" and "Birch" in f["fact"]
                             else f["fact"] for f in findings), "kind": "facts",
                "assertions": [{"statement": f["fact"], "finding_ids": [f["finding_id"]], "kind": "direct"}
                               for f in findings]}]}

    def stage_hook(research_id, stage):
        if stage == "checkpoint:publish_report":
            if fault == "cancel":
                runtime.control_plane.cancel_job(research_id)
            if fault == "revoked":
                from deep_research.team import ResearchTeamProtocolError
                def deny(*args, **kwargs):
                    raise ResearchTeamProtocolError("research_source_access_revoked")
                runtime.control_plane.authorize_job = deny
            if fault == "stale_review":
                current = runtime.team.latest_draft
                runtime.team.latest_draft = lambda rid: current(rid).model_copy(update={"draft_id": "unreviewed"})
            if fault == "source_change":
                (docs / "beta.json").write_text(json.dumps({"doc_id": "beta", "title": "beta", "content": "Revised source."}))

    def open_runtime(*, v3_default=True):
        return ResearchRuntimeService.from_local_catalog(
            database_path=tmp_path / "research.db", documents_dir=docs, planner=TwoDirections(),
            team_model=Model(), draft_protocol_v3=v3_default, publish_protocol_v3=publishing and v3_default, stage_hook=stage_hook)

    runtime = open_runtime()
    try:
        job = runtime.control_plane.create_job(ResearchRequest(query="Compare these approaches.",
            source_scope={"document_ids": list(facts)}, report_spec={"max_words": 45 if fault in {"budget_partial", "short_report"} else 180}), user_id="alice")
        approve(runtime, job)
        if fault == "budget_preflight":
            from agent.config.settings import settings
            monkeypatch.setattr(settings, "RESEARCH_WINDOW_COMPLETION_TOKENS", 7000)
            runtime.scan_once()
            repo = runtime.control_plane.repository
            assert repo.get_job(job.research_id).error_code == "research_cost_window_exceeded"
            assert not repo.list_team_entities("agent_step", job.research_id)
            assert repo.model_tokens_used(job.research_id) == 0
            return
        if fault in {"interrupted", "review_restart"}:
            with pytest.raises(WorkerStopped):
                runtime.scan_once()
            runtime.close()
            runtime = open_runtime(v3_default=fault == "interrupted")
            runtime._resume(job.research_id)
            if fault == "review_restart":
                assert runtime.control_plane.get_job(job.research_id).protocol_version == "research.discovery.v3"
                new_job = runtime.control_plane.enqueue_job(job.request, user_id="alice")
                assert new_job.protocol_version == "research.discovery.legacy"
        else:
            runtime.scan_once()
        if fault == "repair_disconnect":
            failed = runtime.control_plane.get_job(job.research_id)
            assert failed.failure_stage == "repair_report" and failed.error_code == "ChunkedEncodingError"
            assert runtime.control_plane.retry_review(job.research_id).review_recovery_count == 1
            runtime._resume(job.research_id)
        repo = runtime.control_plane.repository
        drafts = repo.list_team_entities("report_draft", job.research_id)
        if fault == "budget_window":
            from types import SimpleNamespace
            from agent.api.research_routes import get_research_snapshot
            from deep_research.access import ResearchAccessError
            from deep_research.progress import ResearchProgressService

            def authorize_document(job, manifest, doc_id):
                if doc_id == "beta":
                    raise ResearchAccessError("research_source_access_revoked", 403)

            snapshot = get_research_snapshot(job.research_id, 0, 50, repo.get_job(job.research_id),
                ResearchProgressService(repo), runtime.control_plane,
                SimpleNamespace(authorize_document=authorize_document))
            assert snapshot.job.error_code == "research_cost_window_exceeded"
            assert [source.doc_id for source in snapshot.progress.budget_recovery_sources] == ["alpha"]
            assert snapshot.progress.budget_recovery_gaps == ["Investigate beta."]
            assert not repo.list_team_entities("report", job.research_id)
            from agent.config.settings import settings
            from deep_research.service import ResearchControlPlaneError
            with monkeypatch.context() as exhausted:
                exhausted.setattr(repo, "model_window_usage", lambda: {
                    "completion_tokens_committed": settings.RESEARCH_WINDOW_COMPLETION_TOKENS,
                    "input_tokens_committed": 0, "model_calls": 0})
                with pytest.raises(ResearchControlPlaneError) as denied:
                    runtime.control_plane.retry_review(job.research_id)
                assert denied.value.code == "research_cost_window_exceeded"
            assert runtime.control_plane.retry_review(job.research_id).review_recovery_count == 1
            runtime._resume(job.research_id)
            assert repo.get_report(job.research_id).review_status == "passed"
            return
        if fault == "budget_partial":
            assert repo.get_job(job.research_id).status == "completed"
            report = repo.get_report(job.research_id)
            assert report.result_status == "degraded" and report.review_status == "passed"
            assert "Aurora" in report.markdown and report.limitations
            return
        if publishing:
            current = repo.get_job(job.research_id)
            assert len(drafts) == (2 if fault in {"revise", "rebind", "repair_disconnect"} else 1), current.error_code
            if fault in {"cancel", "source_change", "outside_patch", "stale_review", "revoked"}:
                assert current.status == ("cancelled" if fault == "cancel" else "failed")
                assert not repo.list_team_entities("report", job.research_id)
                if fault == "outside_patch":
                    assert current.error_code == "research_contract_patch_scope"
                if fault == "stale_review":
                    assert current.error_code == "research_v3_release_review_invalid"
                if fault == "revoked":
                    assert current.error_code == "research_source_access_revoked"
            else:
                assert current.status == "completed", current.error_code
                report = repo.get_report(job.research_id)
                assert report.review_status == "passed"
                if fault == "short_report":
                    assert runtime.team._word_count(report.markdown) <= 45
                    assert len(report.citations) == 2
                    assert calls == ["analysis"]
                if fault == "batch_review":
                    assert len(report.atomic_claims) == 6
                    assert len(reviews) == 3 and reviews.count("whole") == 1
                if fault == "rebind":
                    assert drafts[0].report.markdown == drafts[1].report.markdown
                    assert all("verified" in claim.supports[0].quote for claim in report.atomic_claims
                               if "Birch" in claim.statement)
                    receipts = repo.list_team_entities("report_review", job.research_id)
                    first = next(receipt for receipt in receipts if receipt.revision == drafts[0].revision)
                    assert sum(key != "whole" for key in reviews) == (
                        len(first.assertion_checks)
                        + sum(row["verdict"] != "supported" for row in first.assertion_checks))
                assert "verified" in report.markdown and omitted not in report.markdown
                assert reviews.count("whole") == (2 if fault in {"revise", "review_format", "review_restart", "rebind", "repair_disconnect"} else 1)
                if fault in {"review_format", "review_restart"}:
                    atomic_calls = [key for key in reviews if key != "whole"]
                    assert len(atomic_calls) == len(set(atomic_calls))
            return
        assert len(drafts) == 1, repo.get_job(job.research_id).error_code
        report = drafts[0].report
        assert {item.doc_id for item in report.citations} == set(facts)
        assert any("verified correction" in claim.conditions for claim in report.atomic_claims)
        assert runtime.team._word_count(report.markdown) <= 180
        expected = ["analysis", "summary", "limitations"]
        if fault != "evidence_gap":
            expected.insert(2, "summary")
        if fault == "scope_note_fallback":
            expected.append("limitations")
            assert "The comparison covers only the selected sources." in report.markdown
        assert calls == expected
        assert runtime.team.compose(job.research_id).draft_id == drafts[0].draft_id
        assert calls == expected
    finally:
        runtime.close()
