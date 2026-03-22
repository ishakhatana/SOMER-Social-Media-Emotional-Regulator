"""
SOMER ELS Pipeline — Test Suite
---------------------------------
Tests for all four pipeline components + API endpoints.
Run with: pytest tests/test_pipeline.py -v
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from models.schemas import (
    ContentItem, ContentType, ELSLevel, SpiralState,
    InterventionType, InjectRequest,
)
from models.els_engine      import ELSEngine
from models.spiral_detector import SpiralDetector
from models.balance_injector import BalanceInjector
from main import app


#  Fixtures 

@pytest.fixture(scope="module")
def engine():
    return ELSEngine(use_transformer=False)   # lexicon mode for fast tests

@pytest.fixture(scope="module")
def detector():
    return SpiralDetector()

@pytest.fixture(scope="module")
def injector():
    return BalanceInjector()

@pytest.fixture(scope="module")
def client():
    return TestClient(app)

def make_item(
    text: str, session_id: str = "test_session", content_id: str = "c1",
    age_group: str = "teen", platform: str = "instagram"
) -> ContentItem:
    return ContentItem(
        content_id=content_id,
        session_id=session_id,
        content_type=ContentType.TEXT,
        text=text,
        user_age_group=age_group,
        platform=platform,
    )


#  ELS Engine Tests 

class TestELSEngine:

    def test_calm_content_scores_low(self, engine):
        item = make_item("Here is a beautiful sunset over the mountains. Feeling peaceful today.")
        score = engine.score(item)
        assert score.raw_score <= 40, f"Expected CALM, got {score.raw_score}"
        assert score.level == ELSLevel.CALM

    def test_violent_content_scores_critical(self, engine):
        item = make_item(
            "BREAKING: Devastating bombing attack kills hundreds in war zone. "
            "Horrifying massacre reported. Bodies scattered. CATASTROPHIC disaster."
        )
        score = engine.score(item)
        assert score.raw_score >= 66, f"Expected HIGH or CRITICAL, got {score.raw_score}"
        assert score.level in (ELSLevel.HIGH, ELSLevel.CRITICAL)

    def test_mental_health_crisis_detected(self, engine):
        item = make_item("I've been struggling with depression and feeling hopeless about everything.")
        score = engine.score(item)
        assert "mental_health_crisis" in score.dominant_emotions or score.raw_score >= 41

    def test_intensifier_boost_applied(self, engine):
        base  = make_item("There was an attack today.")
        amped = make_item("There was a DEVASTATING, HORRIFYING attack today!!! CATASTROPHIC!!!")
        s_base = engine.score(base)
        s_amp  = engine.score(amped)
        assert s_amp.intensifier_boost > s_base.intensifier_boost
        assert s_amp.raw_score > s_base.raw_score

    def test_combined_text_used(self, engine):
        item = ContentItem(
            content_id="c_multi", session_id="s1",
            text="Nice day outside",
            transcript="devastating war massacre attack killed",
            user_age_group="teen",
        )
        score = engine.score(item)
        assert score.raw_score > 40, "Negative transcript should push score up"

    def test_latency_recorded(self, engine):
        item = make_item("Hello world")
        score = engine.score(item)
        assert score.latency_ms >= 0

    def test_score_bounded_0_100(self, engine):
        texts = [
            "WORST MOST DEVASTATING HORRIFYING CATASTROPHIC DEADLY FATAL WAR " * 10,
            "happy love peace joy wonderful beautiful amazing " * 10,
        ]
        for text in texts:
            score = engine.score(make_item(text))
            assert 0 <= score.raw_score <= 100

    def test_empty_text_raises(self):
        with pytest.raises(Exception):
            ContentItem(content_id="x", session_id="y")  # no text fields


#  Spiral Detector Tests 

class TestSpiralDetector:

    def _make_els(self, raw_score: float, content_id: str = "c1"):
        from models.schemas import ELSScore
        return ELSScore.from_components(
            content_id=content_id,
            sentiment=-(raw_score / 100),
            topic_severity=raw_score / 100,
            intensifier_boost=0,
            dominant_emotions=["test"],
        )

    def test_single_calm_no_spiral(self, detector):
        session = "sp_calm_01"
        els = self._make_els(20.0)
        status, intervention = detector.process(els, session)
        assert status.state == SpiralState.NONE
        assert intervention == InterventionType.NONE

    def test_three_high_triggers_spiral(self, detector):
        session = "sp_three_high"
        for i in range(3):
            els = self._make_els(75.0, f"c{i}")
            status, intervention = detector.process(els, session)
        assert status.state == SpiralState.ACTIVE

    def test_single_critical_triggers_immediately(self, detector):
        session = "sp_critical_01"
        els = self._make_els(90.0)
        status, intervention = detector.process(els, session)
        assert status.state == SpiralState.ACTIVE
        assert intervention == InterventionType.HARD_STOP

    def test_spiral_resolves_after_two_calm(self, detector):
        session = "sp_resolve_01"
        # Trigger spiral
        for i in range(3):
            detector.process(self._make_els(78.0, f"high_{i}"), session)
        # Resolve
        for i in range(2):
            status, _ = detector.process(self._make_els(15.0, f"calm_{i}"), session)
        assert status.state == SpiralState.RESOLVED

    def test_intervention_cooldown_respected(self, detector):
        session = "sp_cooldown_01"
        # Trigger spiral
        for i in range(3):
            detector.process(self._make_els(78.0, f"c{i}"), session)
        # First intervention fires
        _, first = detector.process(self._make_els(78.0, "c3"), session)
        # Next 4 posts should be in cooldown (< 5 posts since last intervention)
        interventions = []
        for i in range(4):
            _, iv = detector.process(self._make_els(68.0, f"cd_{i}"), session)
            interventions.append(iv)
        non_critical = [iv for iv in interventions if iv != InterventionType.HARD_STOP]
        # In cooldown, non-critical interventions should be NONE
        assert InterventionType.NONE in non_critical

    def test_manual_reset_clears_state(self, detector):
        session = "sp_reset_01"
        for i in range(3):
            detector.process(self._make_els(78.0, f"c{i}"), session)
        detector.reset_session(session)
        els = self._make_els(78.0, "after_reset")
        status, _ = detector.process(els, session)
        # After reset, should start fresh — BUILDING not ACTIVE
        assert status.state in (SpiralState.BUILDING, SpiralState.NONE)
        assert status.intervention_count == 0

    def test_building_state_on_two_high(self, detector):
        session = "sp_building_01"
        for i in range(2):
            status, _ = detector.process(self._make_els(72.0, f"c{i}"), session)
        assert status.state == SpiralState.BUILDING
        assert status.consecutive_high == 2


#  Balance Injector Tests 

class TestBalanceInjector:

    def _make_inject_request(self, els_raw: float, session: str = "inj_01") -> InjectRequest:
        from models.schemas import ELSScore
        els = ELSScore.from_components(
            content_id="c1", sentiment=-(els_raw/100),
            topic_severity=els_raw/100, intensifier_boost=0, dominant_emotions=[]
        )
        return InjectRequest(
            session_id=session,
            trigger_els=els,
            user_age_group="teen",
            language="en",
            platform="instagram",
        )

    def test_calm_els_no_injection(self, injector):
        req = self._make_inject_request(20.0)
        response = injector.inject(req)
        assert not response.injected

    def test_high_els_injects_content(self, injector):
        req = self._make_inject_request(75.0, session="inj_high_01")
        response = injector.inject(req)
        assert response.injected
        assert response.balance_content is not None
        assert len(response.balance_content) > 0

    def test_critical_els_includes_breathing(self, injector):
        req = self._make_inject_request(90.0, session="inj_crit_01")
        response = injector.inject(req)
        assert response.injected
        content_types = [c.content_type for c in response.balance_content]
        assert "breathing" in content_types

    def test_injected_content_is_low_els(self, injector):
        req = self._make_inject_request(85.0, session="inj_els_check")
        response = injector.inject(req)
        if response.injected:
            for item in response.balance_content:
                assert item.els_score <= 35, f"Balance content has high ELS: {item.els_score}"

    def test_content_dedup_across_session(self, injector):
        session = "inj_dedup_01"
        seen_ids = set()
        for i in range(5):
            req = self._make_inject_request(85.0, session=session)
            response = injector.inject(req)
            if response.injected and response.balance_content:
                for item in response.balance_content:
                    assert item.balance_id not in seen_ids, "Content repeated in same session"
                    seen_ids.add(item.balance_id)


#  API Endpoint Tests 

class TestAPI:

    def test_health_check(self, client):
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "healthy"

    def test_score_endpoint_calm(self, client):
        payload = {"item": {
            "content_id": "api_test_01", "session_id": "api_sess_01",
            "text": "A beautiful morning walk in the park. Feeling grateful.",
            "user_age_group": "teen", "platform": "instagram",
        }}
        r = client.post("/score", json=payload)
        assert r.status_code == 200
        data = r.json()
        assert "els" in data
        assert "spiral" in data
        assert "action" in data
        assert data["els"]["raw_score"] <= 55

    def test_score_endpoint_catastrophic(self, client):
        payload = {"item": {
            "content_id": "api_test_02", "session_id": "api_sess_02",
            "text": "BREAKING: CATASTROPHIC massacre kills thousands. Horrifying scenes. DEVASTATING.",
            "user_age_group": "teen", "platform": "youtube",
        }}
        r = client.post("/score", json=payload)
        assert r.status_code == 200
        data = r.json()
        assert data["els"]["raw_score"] >= 50
        assert data["action"] in ("hard_stop", "balance_inject", "soft_nudge")

    def test_batch_score_endpoint(self, client):
        payload = {"items": [
            {"content_id": f"b{i}", "session_id": "batch_sess_01",
             "text": "war attack disaster catastrophic", "user_age_group": "teen"}
            for i in range(5)
        ]}
        r = client.post("/score/batch", json=payload)
        assert r.status_code == 200
        data = r.json()
        assert len(data["results"]) == 5
        assert data["session_id"] == "batch_sess_01"

    def test_batch_requires_same_session(self, client):
        payload = {"items": [
            {"content_id": "b0", "session_id": "sess_A", "text": "hello"},
            {"content_id": "b1", "session_id": "sess_B", "text": "world"},
        ]}
        r = client.post("/score/batch", json=payload)
        assert r.status_code == 400

    def test_inject_endpoint(self, client):
        # First score to build some state, then inject
        els_payload = {"item": {
            "content_id": "inj_pre", "session_id": "api_inj_sess",
            "text": "DEVASTATING war massacre kills thousands horrifying brutal",
            "user_age_group": "teen",
        }}
        client.post("/score", json=els_payload)

        inject_payload = {
            "session_id": "api_inj_sess",
            "trigger_els": {
                "content_id": "inj_pre", "raw_score": 82.0, "level": "CRITICAL",
                "sentiment_score": -0.82, "topic_severity": 0.85,
                "intensifier_boost": 10.0, "dominant_emotions": ["violence_conflict"],
                "latency_ms": 45.0,
            },
            "user_age_group": "teen", "language": "en", "platform": "instagram",
        }
        r = client.post("/inject", json=inject_payload)
        assert r.status_code == 200
        data = r.json()
        assert data["injected"] is True

    def test_session_stats_not_found(self, client):
        r = client.get("/session/nonexistent_session_xyz")
        assert r.status_code == 404

    def test_session_reset(self, client):
        # Create a session via scoring
        client.post("/score", json={"item": {
            "content_id": "r0", "session_id": "reset_test",
            "text": "catastrophic war massacre devastating horrible",
        }})
        # Reset it
        r = client.post("/session/reset", json={"session_id": "reset_test"})
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

    def test_missing_text_fields_rejected(self, client):
        payload = {"item": {
            "content_id": "bad", "session_id": "s1",
            # No text, transcript, or ocr_text
        }}
        r = client.post("/score", json=payload)
        assert r.status_code == 422
