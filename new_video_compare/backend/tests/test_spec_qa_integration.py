"""Unit and integration tests for spec-qa-engine backend integration."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services import spec_qa_service
from main import app, ensure_spec_qa_column


def test_list_profile_options_returns_profiles():
    options = spec_qa_service.list_profile_options()
    assert isinstance(options, list)
    assert len(options) >= 2
    by_id = {opt["profile_id"]: opt for opt in options}
    assert "broadcast.hd.1080p25" in by_id
    assert "social.vertical.1080p" in by_id
    assert by_id["broadcast.hd.1080p25"]["requires_order_duration"] is True
    assert len(by_id["broadcast.hd.1080p25"]["safe_zones"]) >= 2
    assert len(by_id["social.vertical.1080p"]["safe_zones"]) >= 2


def test_list_profile_options_graceful_when_dir_missing(tmp_path):
    missing = tmp_path / "does_not_exist"
    assert spec_qa_service.list_profile_options(profiles_dir=missing) == []


def test_get_spec_profiles_endpoint():
    with TestClient(app) as client:
        resp = client.get("/api/v1/spec-profiles")
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        ids = {item["profile_id"] for item in data}
        assert "broadcast.hd.1080p25" in ids
        assert "social.vertical.1080p" in ids


def test_ensure_spec_qa_column_is_idempotent(tmp_path):
    db_path = tmp_path / "legacy.db"
    test_engine = create_engine(f"sqlite:///{db_path}")
    with test_engine.begin() as conn:
        conn.execute(text("CREATE TABLE comparison_jobs (id INTEGER PRIMARY KEY, job_name TEXT)"))

    ensure_spec_qa_column(db_engine=test_engine)
    cols = {c["name"] for c in inspect(test_engine).get_columns("comparison_jobs")}
    assert "spec_qa_report" in cols

    # Second call must be a no-op without raising
    ensure_spec_qa_column(db_engine=test_engine)
    cols_after = {c["name"] for c in inspect(test_engine).get_columns("comparison_jobs")}
    assert "spec_qa_report" in cols_after


def test_evaluate_emission_file_passes_order_context_and_profile():
    from engine.schema import CheckResult, CheckSource, CheckStatus, RuleStrength, Verdict, VerdictStatus

    mock_verdict = Verdict(
        verdict=VerdictStatus.PASS,
        flags=[],
        profile_id="broadcast.hd.1080p25",
        profile_sha256="a" * 64,
        checks=[
            CheckResult(
                rule_id="video.duration_s",
                status=CheckStatus.PASS,
                strength=RuleStrength.REQUIRED,
                source=CheckSource.ORDER,
                measured=15.0,
                required=15.0,
                message="ok",
            )
        ],
    )

    with patch("engine.runner.QAEngine.evaluate_file", return_value=mock_verdict) as mock_eval:
        report = spec_qa_service.evaluate_emission_file(
            "/tmp/fake_emis.mp4",
            "broadcast.hd.1080p25",
            expected_duration_s=15.0,
        )

    assert mock_eval.called
    _, kwargs = mock_eval.call_args
    assert kwargs["order_context"] is not None
    assert kwargs["order_context"].values == {"video.duration_s": 15.0}
    assert report["verdict"] == "PASS"
    assert report["profile_id"] == "broadcast.hd.1080p25"
    assert len(report["passed_items"]) == 1
    assert len(report["safe_zones"]) >= 2


def test_evaluate_emission_file_error_fallback_returns_valid_report():
    with patch("services.spec_qa_service._load_registry", return_value=None):
        report = spec_qa_service.evaluate_emission_file(
            "/tmp/fake_emis.mp4",
            "broadcast.hd.1080p25",
        )
    assert report["verdict"] == "ERROR"
    assert report["profile_id"] == "broadcast.hd.1080p25"
    assert isinstance(report["failed_items"], list)
    assert isinstance(report["review_items"], list)
    assert isinstance(report["passed_items"], list)
