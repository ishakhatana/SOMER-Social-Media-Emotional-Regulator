"""
SOMER ELS Pipeline — Spiral Detector
--------------------------------------
Tracks emotional load accumulation across a user's scroll session and fires
intervention signals when a negativity spiral is detected.

State Machine:
  NONE → BUILDING (1–2 consecutive HIGH/CRITICAL posts)
       → ACTIVE   (3rd consecutive HIGH/CRITICAL, or any CRITICAL)
       → RESOLVED (2 consecutive CALM posts after ACTIVE)
       → NONE     (manual reset or session end)

Design decisions:
  - Session state is held in memory (Redis in production).
  - All session data is keyed by anonymised session_id — no PII.
  - Rolling window of last 10 ELS scores drives avg_els calculation.
  - Intervention throttle: won't fire more than once per 5 posts.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

from models.schemas import (
    ELSScore, ELSLevel, SpiralState, SpiralStatus, InterventionType
)

logger = logging.getLogger("somer.spiral")


#  Thresholds (tunable, will move to config) 

SPIRAL_TRIGGER_CONSECUTIVE   = 3      # n consecutive HIGH/CRITICAL to trigger spiral
SINGLE_CRITICAL_TRIGGERS     = True   # single CRITICAL always triggers spiral immediately
SPIRAL_RESOLVE_CONSECUTIVE   = 2      # n consecutive CALM to resolve spiral
HIGH_ELS_THRESHOLD           = ELSLevel.HIGH
INTERVENTION_COOLDOWN_POSTS  = 5      # minimum posts between interventions
ROLLING_WINDOW_SIZE          = 10     # posts for rolling avg ELS


#  Session State 

@dataclass
class SessionState:
    session_id:         str
    spiral_state:       SpiralState         = SpiralState.NONE
    consecutive_high:   int                 = 0
    consecutive_calm:   int                 = 0
    total_posts:        int                 = 0
    intervention_count: int                 = 0
    posts_since_last_intervention: int      = 0
    els_history:        deque               = field(default_factory=lambda: deque(maxlen=ROLLING_WINDOW_SIZE))

    def rolling_avg_els(self) -> float:
        if not self.els_history:
            return 0.0
        return round(sum(self.els_history) / len(self.els_history), 2)

    def to_status(self, intervention: InterventionType) -> SpiralStatus:
        return SpiralStatus(
            session_id=self.session_id,
            state=self.spiral_state,
            consecutive_high=self.consecutive_high,
            consecutive_calm=self.consecutive_calm,
            session_avg_els=self.rolling_avg_els(),
            total_posts_scored=self.total_posts,
            intervention_count=self.intervention_count,
            recommended_intervention=intervention,
        )


#  Spiral Detector 

class SpiralDetector:
    """
    Stateful per-session spiral detector.

    One SpiralDetector instance manages ALL sessions.
    Session state is stored in an in-memory dict (swap for Redis in production).

    Usage:
        detector = SpiralDetector()
        spiral_status = detector.process(els_score)
    """

    def __init__(self):
        self._sessions: dict[str, SessionState] = {}
        logger.info("SpiralDetector initialised.")

    #  Public API 

    def process(self, els: ELSScore, session_id: str) -> tuple[SpiralStatus, InterventionType]:
        """
        Feed a scored content item into the session state machine.

        Returns:
            (SpiralStatus, InterventionType) — current state + recommended action.
        """
        state = self._get_or_create_session(session_id)
        state.total_posts += 1
        state.posts_since_last_intervention += 1
        state.els_history.append(els.raw_score)

        prev_spiral = state.spiral_state
        self._transition(state, els)
        intervention = self._recommend_intervention(state, els)

        if intervention != InterventionType.NONE:
            state.intervention_count += 1
            state.posts_since_last_intervention = 0

        if state.spiral_state != prev_spiral:
            logger.info(
                f"[Spiral] session={session_id} {prev_spiral.value} → {state.spiral_state.value} "
                f"(consecutive_high={state.consecutive_high}, els={els.raw_score})"
            )

        return state.to_status(intervention), intervention

    def reset_session(self, session_id: str) -> None:
        """Manually reset a session (e.g. user taps 'I feel better')."""
        if session_id in self._sessions:
            self._sessions[session_id] = SessionState(session_id=session_id)
            logger.info(f"[Spiral] Session {session_id} manually reset.")

    def get_session_stats(self, session_id: str) -> Optional[SessionState]:
        return self._sessions.get(session_id)

    def active_session_count(self) -> int:
        return len(self._sessions)

    #  State Machine 

    def _transition(self, state: SessionState, els: ELSScore) -> None:
        """
        Core state machine transitions based on incoming ELS level.

        Transition table:
        
         Current   Condition             Next             
        
         NONE      CRITICAL post         ACTIVE           
         NONE      HIGH/ELEVATED post    BUILDING         
         NONE      CALM post             NONE (no change) 
        
         BUILDING  n_high ≥ trigger      ACTIVE           
         BUILDING  CRITICAL post         ACTIVE           
         BUILDING  CALM post             NONE (reset)     
        
         ACTIVE    n_calm ≥ resolve      RESOLVED         
         ACTIVE    HIGH/CRITICAL post    ACTIVE (persist) 
        
         RESOLVED  Any HIGH/CRITICAL     BUILDING         
         RESOLVED  CALM posts            NONE             
        
        """
        is_high     = els.level in (ELSLevel.HIGH, ELSLevel.CRITICAL)
        is_critical = els.level == ELSLevel.CRITICAL
        is_calm     = els.level == ELSLevel.CALM

        if state.spiral_state == SpiralState.NONE:
            if is_critical and SINGLE_CRITICAL_TRIGGERS:
                state.spiral_state   = SpiralState.ACTIVE
                state.consecutive_high = 1
                state.consecutive_calm = 0
            elif is_high:
                state.consecutive_high += 1
                state.consecutive_calm  = 0
                if state.consecutive_high >= SPIRAL_TRIGGER_CONSECUTIVE:
                    state.spiral_state = SpiralState.ACTIVE
                else:
                    state.spiral_state = SpiralState.BUILDING
            else:
                state.consecutive_high = 0  # reset on any non-high post

        elif state.spiral_state == SpiralState.BUILDING:
            if is_critical and SINGLE_CRITICAL_TRIGGERS:
                state.spiral_state   = SpiralState.ACTIVE
                state.consecutive_calm = 0
            elif is_high:
                state.consecutive_high += 1
                state.consecutive_calm  = 0
                if state.consecutive_high >= SPIRAL_TRIGGER_CONSECUTIVE:
                    state.spiral_state = SpiralState.ACTIVE
            else:
                # Any calm post breaks a building spiral
                state.consecutive_high = 0
                state.consecutive_calm += 1
                state.spiral_state     = SpiralState.NONE

        elif state.spiral_state == SpiralState.ACTIVE:
            if is_calm:
                state.consecutive_calm += 1
                state.consecutive_high  = 0
                if state.consecutive_calm >= SPIRAL_RESOLVE_CONSECUTIVE:
                    state.spiral_state = SpiralState.RESOLVED
                    logger.info(f"[Spiral] session={state.session_id} spiral resolved naturally.")
            elif is_high:
                state.consecutive_high += 1
                state.consecutive_calm  = 0  # reset calm counter

        elif state.spiral_state == SpiralState.RESOLVED:
            if is_high:
                state.consecutive_high = 1
                state.consecutive_calm = 0
                state.spiral_state     = SpiralState.BUILDING
            elif is_calm:
                state.consecutive_calm += 1
                if state.consecutive_calm >= 3:
                    state.spiral_state = SpiralState.NONE

    def _recommend_intervention(
        self, state: SessionState, els: ELSScore
    ) -> InterventionType:
        """
        Map current state + ELS level to a concrete intervention type.
        Respects cooldown to avoid overwhelming the user with prompts.
        """
        # Cooldown check: don't intervene too frequently
        cooldown_active = (
            state.posts_since_last_intervention < INTERVENTION_COOLDOWN_POSTS
            and state.intervention_count > 0
        )

        if els.level == ELSLevel.CRITICAL:
            # Critical always fires, even in cooldown
            return InterventionType.HARD_STOP

        if cooldown_active:
            return InterventionType.NONE

        if state.spiral_state == SpiralState.ACTIVE:
            return InterventionType.BALANCE_INJECT

        if state.spiral_state == SpiralState.BUILDING and state.consecutive_high >= 2:
            return InterventionType.BALANCE_INJECT

        if els.level == ELSLevel.ELEVATED and state.rolling_avg_els() > 55:
            return InterventionType.SOFT_NUDGE

        return InterventionType.NONE

    #  Session Management 

    def _get_or_create_session(self, session_id: str) -> SessionState:
        if session_id not in self._sessions:
            self._sessions[session_id] = SessionState(session_id=session_id)
            logger.debug(f"[Spiral] New session created: {session_id}")
        return self._sessions[session_id]

    def purge_stale_sessions(self, max_sessions: int = 100_000) -> int:
        """
        Safety valve: evict oldest sessions if memory grows large.
        Production: use Redis TTL instead.
        """
        if len(self._sessions) <= max_sessions:
            return 0
        excess = len(self._sessions) - max_sessions
        stale_keys = list(self._sessions.keys())[:excess]
        for key in stale_keys:
            del self._sessions[key]
        logger.warning(f"[Spiral] Purged {excess} stale sessions.")
        return excess


#  Singleton 

_detector_instance: Optional[SpiralDetector] = None

def get_spiral_detector() -> SpiralDetector:
    global _detector_instance
    if _detector_instance is None:
        _detector_instance = SpiralDetector()
    return _detector_instance
