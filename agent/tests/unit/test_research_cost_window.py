"""Durable aggregate admission across jobs, connections, planning and failures."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock
import sqlite3

import pytest
import requests

from agent.config.settings import settings
from agent.schemas.research import ResearchJob, ResearchRequest
from deep_research.repository import SQLiteResearchRepository
from deep_research.model_budget import completion_budget_scope, post_completion, ResearchTokenBudgetExceeded


def jobs(repo):
    for rid in ["r1", "r2"]:
        repo.create_job(ResearchJob(research_id=rid, user_id="alice", request=ResearchRequest(query="Explain access requirements.")))


@pytest.mark.parametrize("dimension", ["completion", "input", "calls"])
def test_new_job_and_restart_cannot_reset_shared_allowance(tmp_path, monkeypatch, dimension):
    monkeypatch.setattr(settings, "RESEARCH_WINDOW_COMPLETION_TOKENS", 1000 if dimension == "completion" else 10000)
    monkeypatch.setattr(settings, "RESEARCH_WINDOW_INPUT_TOKENS", 1000 if dimension == "input" else 10000)
    monkeypatch.setattr(settings, "RESEARCH_WINDOW_MODEL_CALLS", 1 if dimension == "calls" else 20)
    path = tmp_path / "research.db"
    repo = SQLiteResearchRepository(path)
    jobs(repo)
    repo.reserve_model_tokens("r1", 600, 2000, input_tokens=600, phase="planning")
    repo.close()
    repo = SQLiteResearchRepository(path)
    try:
        assert repo.model_tokens_used("r1") == 0
        assert repo.model_tokens_used("r1", "planning") == 600
        with pytest.raises(ResearchTokenBudgetExceeded, match="cost_window"):
            repo.reserve_model_tokens("r2", 600, 2000, input_tokens=600)
        assert repo.model_window_usage()["model_calls"] == 1
    finally:
        repo.close()


def test_two_database_connections_cannot_both_spend_the_last_window_tokens(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "RESEARCH_WINDOW_COMPLETION_TOKENS", 1000)
    path = tmp_path / "research.db"
    first, second = SQLiteResearchRepository(path), SQLiteResearchRepository(path)
    jobs(first)
    barrier = Barrier(2)
    def reserve(repo, rid):
        barrier.wait(timeout=5)
        try:
            repo.reserve_model_tokens(rid, 600, 2000)
            return True
        except ResearchTokenBudgetExceeded:
            return False
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = [pool.submit(reserve, first, "r1"), pool.submit(reserve, second, "r2")]
            assert sum(f.result() for f in pending) == 1
        assert first.model_window_usage()["completion_tokens_committed"] == 600
    finally:
        first.close()
        second.close()


def test_actual_usage_reconciles_but_repeated_settlement_does_not_refund_twice(tmp_path):
    repo = SQLiteResearchRepository(tmp_path / "r.db")
    jobs(repo)
    try:
        reservation = repo.reserve_model_tokens("r1", 600, 2000, input_tokens=1000)
        repo.settle_model_tokens(reservation, 200, 300)
        repo.settle_model_tokens(reservation, 0, 0)
        window = repo.model_window_usage()
        assert window["completion_tokens_committed"] == 200 and window["input_tokens_committed"] == 300
        assert window["unknown_completion_reservations"] == 0
        assert repo.model_usage_summary("r1")["execution"]["reported_input_tokens"] == 300
    finally:
        repo.close()


def test_ambiguous_timeout_has_no_automatic_paid_replay_and_keeps_reservation(tmp_path, monkeypatch):
    repo = SQLiteResearchRepository(tmp_path / "r.db")
    jobs(repo)
    post = Mock(side_effect=requests.ReadTimeout("unknown provider completion"))
    monkeypatch.setattr(requests.Session, "post", post)
    try:
        with completion_budget_scope(2000,
            request_reserve_hook=lambda cap, inputs: repo.reserve_model_tokens("r1", cap, 2000, input_tokens=inputs),
            request_settle_hook=repo.settle_model_tokens):
            with pytest.raises(requests.ReadTimeout):
                post_completion("https://model.test", "test", {"max_tokens": 600, "messages": []}, 10)
        assert post.call_count == 1
        usage = repo.model_usage_summary("r1")["execution"]
        assert usage["unknown_completion_reservations"] == 600
        assert usage["estimated_input_reservations"] >= 1024
    finally:
        repo.close()


def test_unknown_reservation_does_not_age_out_and_enable_another_paid_attempt(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "RESEARCH_WINDOW_COMPLETION_TOKENS", 1000)
    repo = SQLiteResearchRepository(tmp_path / "r.db")
    jobs(repo)
    try:
        reservation = repo.reserve_model_tokens("r1", 600, 2000, input_tokens=1000)
        with repo._connection:
            repo._connection.execute("UPDATE research_model_usage SET created_at='2000-01-01T00:00:00+00:00'")
        with pytest.raises(ResearchTokenBudgetExceeded):
            repo.reserve_model_tokens("r2", 600, 2000)
        repo.settle_model_tokens(reservation, 200, 300)
        assert repo.model_window_usage()["completion_tokens_committed"] == 0
    finally:
        repo.close()


def test_old_four_column_ledger_is_migrated_without_losing_charges(tmp_path):
    path = tmp_path / "old.db"
    repo = SQLiteResearchRepository(path)
    jobs(repo)
    repo.close()
    with sqlite3.connect(path) as connection:
        connection.execute("DROP TABLE research_model_usage")
        connection.execute("CREATE TABLE research_model_usage (request_id TEXT PRIMARY KEY,research_id TEXT,reserved_tokens INTEGER,charged_tokens INTEGER)")
        connection.execute("INSERT INTO research_model_usage VALUES ('old','r1',600,600)")
    repo = SQLiteResearchRepository(path)
    try:
        assert repo.model_tokens_used("r1") == 600
        assert repo.model_window_usage()["unknown_completion_reservations"] == 600
    finally:
        repo.close()
