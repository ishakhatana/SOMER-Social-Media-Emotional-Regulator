"""
SOMER ELS Pipeline — FastAPI Service
--------------------------------------
Endpoints:
  POST /score          → Score single item + spiral + intervention
  POST /score/batch    → Score up to 50 items
  POST /inject         → Get balance content for spiral event
  GET  /session/{id}   → Session stats
  POST /session/reset  → Reset session
  GET  /health         → Health check + active ELS mode
  POST /debug/score    → Full internal breakdown for debugging
  POST /debug/spiral   → Simulate spiral with N consecutive texts
"""

from __future__ import annotations

import logging
import os
import time
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from models.schemas import (
    ScoreRequest, ScoreResponse,
    BatchScoreRequest, BatchScoreResponse,
    InjectRequest, InjectResponse,
    SessionResetRequest, SessionStatsResponse,
    SpiralState, InterventionType, ContentItem,
)
from models.els_engine      import get_els_engine
from models.spiral_detector import get_spiral_detector
from models.balance_injector import get_balance_injector

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(name)-20s | %(levelname)-8s | %(message)s",
)
logger = logging.getLogger("somer.api")


#  Helpers 

def _use_transformer() -> bool:
    return os.getenv("USE_TRANSFORMER", "false").lower() == "true"

def _engine():
    return get_els_engine(use_transformer=_use_transformer())


#  Lifecycle 

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("SOMER ELS Service starting up...")
    _engine()
    get_spiral_detector()
    get_balance_injector()
    logger.info(f"Pipeline ready [transformer={'ON' if _use_transformer() else 'OFF (lexicon mode)'}]")
    yield
    logger.info("SOMER ELS Service shutting down.")


#  App 

app = FastAPI(
    title="SOMER ELS Pipeline API",
    description="Real-time Emotion Load Scoring, Spiral Detection, and Balance Content Injection.",
    version="1.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled exception: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal pipeline error."},
    )


#  System 

@app.get("/health", tags=["System"])
async def health_check():
    """Health check — shows which ELS mode is active."""
    detector = get_spiral_detector()
    engine   = _engine()
    return {
        "status":   "healthy",
        "pipeline": {
            "els_engine":       "ready",
            "els_mode":         engine.get_mode(),
            "spiral_detector":  "ready",
            "balance_injector": "ready",
            "active_sessions":  detector.active_session_count(),
        }
    }


#  Core Pipeline 

@app.post("/score", response_model=ScoreResponse, tags=["ELS Pipeline"])
async def score_content(request: ScoreRequest) -> ScoreResponse:
    """Score a single content item through the full pipeline."""
    item = request.item
    els  = _engine().score(item)
    spiral_status, intervention = get_spiral_detector().process(els, item.session_id)
    message = _compose_message(spiral_status.state, intervention, els.raw_score)
    logger.info(
        f"[/score] session={item.session_id} content={item.content_id} "
        f"els={els.raw_score} level={els.level} "
        f"spiral={spiral_status.state} action={intervention}"
    )
    return ScoreResponse(els=els, spiral=spiral_status, action=intervention, message=message)


@app.post("/score/batch", response_model=BatchScoreResponse, tags=["ELS Pipeline"])
async def score_batch(request: BatchScoreRequest) -> BatchScoreResponse:
    """Score up to 50 items in one call. All items must share the same session_id."""
    if len({item.session_id for item in request.items}) > 1:
        raise HTTPException(status_code=400, detail="All items must share the same session_id.")
    session_id = request.items[0].session_id
    results    = []
    engine     = _engine()
    detector   = get_spiral_detector()
    for item in request.items:
        els                  = engine.score(item)
        spiral, intervention = detector.process(els, session_id)
        message              = _compose_message(spiral.state, intervention, els.raw_score)
        results.append(ScoreResponse(els=els, spiral=spiral, action=intervention, message=message))
    return BatchScoreResponse(
        results=results, session_id=session_id,
        final_spiral_state=results[-1].spiral.state if results else SpiralState.NONE,
    )


@app.post("/inject", response_model=InjectResponse, tags=["ELS Pipeline"])
async def inject_balance(request: InjectRequest) -> InjectResponse:
    """Get balance content for a detected spiral event."""
    response = get_balance_injector().inject(request)
    logger.info(f"[/inject] session={request.session_id} injected={response.injected} type={response.intervention_type}")
    return response


#  Session 

@app.get("/session/{session_id}", response_model=SessionStatsResponse, tags=["Session"])
async def get_session_stats(session_id: str) -> SessionStatsResponse:
    """Get current session stats for a session_id."""
    state = get_spiral_detector().get_session_stats(session_id)
    if state is None:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
    els_history = list(state.els_history)
    avg_last_10 = sum(els_history[-10:]) / len(els_history[-10:]) if els_history else 0.0
    return SessionStatsResponse(
        session_id=session_id,
        spiral=state.to_status(InterventionType.NONE),
        history_size=len(els_history),
        avg_els_last_10=round(avg_last_10, 2),
    )


@app.post("/session/reset", tags=["Session"])
async def reset_session(request: SessionResetRequest):
    """Reset session spiral state and seen-content history."""
    get_spiral_detector().reset_session(request.session_id)
    get_balance_injector().reset_session(request.session_id)
    logger.info(f"[/session/reset] session={request.session_id} reset.")
    return {"status": "ok", "session_id": request.session_id, "message": "Session reset."}


#  Debug Endpoints 

class DebugScoreRequest(BaseModel):
    text:           str
    session_id:     str = "debug"
    user_age_group: str = "teen"
    platform:       str = "youtube"

class DebugSpiralRequest(BaseModel):
    texts:          list[str]
    session_id:     str = "debug_spiral"
    user_age_group: str = "teen"
    platform:       str = "youtube"
    auto_reset:     bool = True   # reset session before running


@app.post("/debug/score", tags=["Debug"])
async def debug_score(request: DebugScoreRequest):
    """
    Full internal breakdown of ELS scoring for a single text.
    Shows exactly how each component contributes to the final score.
    Useful for understanding why a text scored the way it did.
    """
    from models.els_engine import TOPIC_TAXONOMY, INTENSIFIERS, STRUCTURAL_AMPLIFIERS, NEGATOR_REDUCTION
    import re

    text   = request.text
    engine = _engine()

    #  Component 1: Topic severity (with negation detail) 
    topic_detail = []
    for t in TOPIC_TAXONOMY:
        if t["pattern"].search(text):
            weight        = t["weight"]
            negated       = False
            negator_match = None
            if "negator" in t:
                nm = t["negator"].search(text)
                if nm:
                    negated       = True
                    negator_match = nm.group(0)
                    weight        = round(weight * NEGATOR_REDUCTION, 4)
            topic_detail.append({
                "category":      t["category"],
                "base_weight":   t["weight"],
                "negated":       negated,
                "negator_token": negator_match,
                "effective_weight": weight,
            })

    topic_detail.sort(key=lambda x: x["effective_weight"], reverse=True)
    final_topic_sev = 0.0
    if topic_detail:
        final_topic_sev = topic_detail[0]["effective_weight"]
        if len(topic_detail) > 1:
            final_topic_sev = min(1.0, final_topic_sev + topic_detail[1]["effective_weight"] * 0.2)

    #  Component 2: Intensifier boost 
    intensifier_detail = []
    for word, weight in INTENSIFIERS.items():
        if re.search(rf"\b{word}\b", text, re.I):
            intensifier_detail.append({"word": word, "boost": weight})
    structural_detail = []
    for pat, weight in STRUCTURAL_AMPLIFIERS:
        matches = pat.findall(text)
        if matches:
            count = min(len(matches), 3)
            structural_detail.append({
                "pattern": pat.pattern,
                "matches": matches[:3],
                "boost":   round(count * weight, 2),
            })
    total_boost = min(
        sum(i["boost"] for i in intensifier_detail) +
        sum(s["boost"] for s in structural_detail),
        20.0
    )

    #  Component 3: Full ELS score 
    item = ContentItem(
        content_id="debug", session_id=request.session_id,
        text=text, user_age_group=request.user_age_group,
        platform=request.platform,
    )
    t0        = time.perf_counter()
    els       = engine.score(item)
    latency   = (time.perf_counter() - t0) * 1000

    #  ELS formula breakdown 
    sentiment    = els.sentiment_score
    base_score   = round((1 - sentiment) / 2 * 100, 2)
    formula_els  = round(
        base_score * 0.55 + final_topic_sev * 100 * 0.35 + total_boost * 0.10, 2
    )

    #  Spiral state (without advancing it) 
    spiral_state = get_spiral_detector().get_session_stats(request.session_id)

    return {
        "input": {
            "text":     text,
            "platform": request.platform,
            "age_group": request.user_age_group,
        },
        "els_mode": engine.get_mode(),
        "final_score": {
            "raw_score": els.raw_score,
            "level":     els.level.value if hasattr(els.level, 'value') else str(els.level),
            "latency_ms": round(latency, 2),
        },
        "component_breakdown": {
            "sentiment": {
                "score":       sentiment,
                "base_score":  base_score,
                "contribution": round(base_score * 0.55, 2),
                "weight":      "55%",
            },
            "topic_severity": {
                "final_severity":   round(final_topic_sev, 4),
                "contribution":     round(final_topic_sev * 100 * 0.35, 2),
                "weight":           "35%",
                "matched_topics":   topic_detail,
            },
            "intensifier_boost": {
                "total_boost":      round(total_boost, 2),
                "contribution":     round(total_boost * 0.10, 2),
                "weight":           "10%",
                "lexical_matches":  intensifier_detail,
                "structural_matches": structural_detail,
            },
        },
        "formula": (
            f"ELS = {base_score} × 0.55 "
            f"+ {round(final_topic_sev * 100, 2)} × 0.35 "
            f"+ {round(total_boost, 2)} × 0.10 "
            f"= {formula_els} "
            f"(blended final: {els.raw_score})"
        ),
        "spiral_context": {
            "state":            spiral_state.spiral_state if spiral_state else "NEW_SESSION",
            "consecutive_high": spiral_state.consecutive_high if spiral_state else 0,
            "intervention_count": spiral_state.intervention_count if spiral_state else 0,
            "posts_since_intervention": spiral_state.posts_since_last_intervention if spiral_state else 0,
        },
        "why_no_action": _explain_no_action(els, spiral_state),
    }


@app.post("/debug/spiral", tags=["Debug"])
async def debug_spiral(request: DebugSpiralRequest):
    """
    Simulate a spiral by scoring multiple texts in sequence.
    Shows the state machine transition after each post.
    Perfect for testing whether 3 negative texts trigger a spiral.
    """
    if request.auto_reset:
        get_spiral_detector().reset_session(request.session_id)
        get_balance_injector().reset_session(request.session_id)

    engine   = _engine()
    detector = get_spiral_detector()
    steps    = []

    for i, text in enumerate(request.texts):
        item = ContentItem(
            content_id=f"spiral_test_{i+1}",
            session_id=request.session_id,
            text=text,
            user_age_group=request.user_age_group,
            platform=request.platform,
        )
        els                  = engine.score(item)
        spiral, intervention = detector.process(els, request.session_id)

        steps.append({
            "post":         i + 1,
            "text":         text[:80] + ("..." if len(text) > 80 else ""),
            "els_score":    els.raw_score,
            "level":        els.level.value if hasattr(els.level, 'value') else str(els.level),
            "emotions":     els.dominant_emotions,
            "spiral_state": spiral.state.value if hasattr(spiral.state, 'value') else str(spiral.state),
            "consecutive_high": spiral.consecutive_high,
            "intervention": intervention.value if hasattr(intervention, 'value') else str(intervention),
            "note":         _step_note(i + 1, els, spiral, intervention),
        })

    final = steps[-1] if steps else {}
    return {
        "session_id":       request.session_id,
        "total_posts":      len(request.texts),
        "final_state":      final.get("spiral_state", "NONE"),
        "spiral_triggered": final.get("spiral_state") in ("ACTIVE", "RESOLVED"),
        "steps":            steps,
        "diagnosis":        _spiral_diagnosis(steps),
    }


#  Internal Helpers 

def _compose_message(spiral: SpiralState, intervention: InterventionType, els_score: float) -> str:
    if intervention == InterventionType.HARD_STOP:
        return "Critical emotional load detected. Initiating hard stop + breathing prompt."
    if intervention == InterventionType.BALANCE_INJECT:
        return f"Spiral {'active' if spiral == SpiralState.ACTIVE else 'building'} (ELS {els_score:.0f}). Injecting balance content."
    if intervention == InterventionType.SOFT_NUDGE:
        return f"Elevated ELS ({els_score:.0f}). Showing gentle nudge."
    if spiral == SpiralState.RESOLVED:
        return "Spiral resolved. Feed returning to normal."
    return f"ELS {els_score:.0f} — no action required."


def _explain_no_action(els, spiral_state) -> str:
    """Plain-English explanation of why no action fired."""
    if spiral_state is None:
        return "First post in session — spiral detector initialising."

    level = els.level.value if hasattr(els.level, 'value') else str(els.level)

    if level == "CALM":
        return f"ELS {els.raw_score} is CALM (≤40) — well below spiral threshold. Post is not high-stress content."

    if level == "ELEVATED":
        return (
            f"ELS {els.raw_score} is ELEVATED (41–65) — above neutral but below HIGH threshold (66). "
            f"Spiral requires HIGH level posts (ELS ≥66) to trigger. "
            f"Try texts with more explicit disaster/crisis/distress language."
        )

    cooldown_active = (
        spiral_state.posts_since_last_intervention < 5
        and spiral_state.intervention_count > 0
    )
    if cooldown_active:
        remaining = 5 - spiral_state.posts_since_last_intervention
        return (
            f"ELS {els.raw_score} is HIGH — but cooldown is active. "
            f"{remaining} more posts needed before next intervention fires. "
            f"Call POST /session/reset to clear cooldown."
        )

    consec = spiral_state.consecutive_high
    if consec < 3:
        return (
            f"ELS {els.raw_score} is HIGH — spiral is BUILDING ({consec}/3 consecutive HIGH posts). "
            f"Need {3 - consec} more HIGH posts in a row to trigger ACTIVE spiral."
        )

    return f"ELS {els.raw_score} scored HIGH — check spiral state for details."


def _step_note(step: int, els, spiral, intervention) -> str:
    level = els.level.value if hasattr(els.level, 'value') else str(els.level)
    intvn = intervention.value if hasattr(intervention, 'value') else str(intervention)
    if intvn != "none":
        return f" INTERVENTION FIRED: {intvn}"
    if level in ("HIGH", "CRITICAL"):
        return f" HIGH/CRITICAL — building toward spiral ({spiral.consecutive_high}/3)"
    if level == "ELEVATED":
        return f" ELEVATED — not high enough to build spiral (need ELS ≥66)"
    return " CALM — no concern"


def _spiral_diagnosis(steps: list) -> str:
    if not steps:
        return "No posts scored."
    high_count = sum(1 for s in steps if s["level"] in ("HIGH", "CRITICAL"))
    triggered  = any(s["spiral_state"] == "ACTIVE" for s in steps)
    elevated_only = all(s["level"] == "ELEVATED" for s in steps)

    if triggered:
        trigger_step = next(i+1 for i, s in enumerate(steps) if s["spiral_state"] == "ACTIVE")
        return f" Spiral triggered at post {trigger_step}. Intervention fired successfully."

    if elevated_only:
        scores = [s['els_score'] for s in steps]
        return (
            f" All {len(steps)} posts scored ELEVATED (scores: {scores}). "
            f"Spiral requires HIGH level (ELS ≥66). "
            f"Try stronger distress/disaster language to push scores above 66."
        )

    if high_count > 0 and high_count < 3:
        scores = [s['els_score'] for s in steps]
        return (
            f" {high_count}/{len(steps)} posts reached HIGH level (scores: {scores}). "
            f"Need 3 consecutive HIGH posts for spiral. "
            f"Make sure all 3 texts score HIGH — mixed ELEVATED/HIGH won't trigger."
        )

    cooldown = any(
        "cooldown" in s.get("note", "").lower() or
        s.get("intervention") == "none" and s.get("level") in ("HIGH","CRITICAL")
        for s in steps
    )
    if cooldown:
        return " Cooldown was active — reset session first with POST /session/reset."

    return (
        f"Scores: {[s['els_score'] for s in steps]}. "
        f"High posts: {high_count}. Check individual step notes above."
    )


#  Entry Point 

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
        reload=os.getenv("ENV", "production") == "development",
        workers=int(os.getenv("WORKERS", "1")),
        log_level="info",
    )
