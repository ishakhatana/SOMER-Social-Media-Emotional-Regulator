"""
SOMER ELS Pipeline — Balance Content Injector
-----------------------------------------------
Selects and returns curated uplifting content when a spiral is detected.

Strategy:
  1. Filter content library by age group, language, and ELS ≤ 35.
  2. Prioritise by intervention type:
       SOFT_NUDGE   → 1 uplifting card
       BALANCE_INJECT → 2 mixed cards (factual context + uplifting)
       HARD_STOP    → breathing prompt + 2 cards
  3. Avoid content the user has seen in this session (dedup by balance_id).
  4. Localise by platform tone (YouTube: video-style; Instagram: visual card style).

Production note:
  - Content library backed by a CMS (Contentful / Strapi) with editorial review.
  - Each card validated by clinical psychologists before publication.
  - This file uses a static seed library for dev/test.
"""

from __future__ import annotations

import random
import logging
from typing import Optional

from models.schemas import (
    BalanceContent, InterventionType, InjectRequest, InjectResponse
)

logger = logging.getLogger("somer.injector")


#  Seed Content Library 
# Production: fetched from CMS API with caching.
# Each item must have els_score ≤ 35.

CONTENT_LIBRARY: list[dict] = [
    #  Factual Context Cards 
    {
        "balance_id": "fc_001", "content_type": "factual_card",
        "title": "Putting it in Perspective",
        "body": (
            "While today's headlines feel overwhelming, global extreme poverty has "
            "fallen by more than half since 1990 — over 1 billion people lifted out. "
            "Progress is real, even when it doesn't trend."
        ),
        "tags": ["perspective", "global_progress", "anxiety_relief"],
        "age_group": "teen", "language": "en", "els_score": 12.0,
    },
    {
        "balance_id": "fc_002", "content_type": "factual_card",
        "title": "Climate: The Other Side of the Story",
        "body": (
            "Renewable energy is now the cheapest electricity source in history. "
            "Solar capacity has grown 300x in the last decade. "
            "The transition is happening — faster than most models predicted."
        ),
        "tags": ["climate", "solutions", "hope"],
        "age_group": "teen", "language": "en", "els_score": 15.0,
    },
    {
        "balance_id": "fc_003", "content_type": "factual_card",
        "title": "About the News You Just Saw",
        "body": (
            "Negative news gets 6× more clicks than positive news — "
            "so algorithms flood your feed with it. "
            "That doesn't mean the world is only bad. "
            "It means the feed is designed to make it feel that way."
        ),
        "tags": ["media_literacy", "algorithms", "awareness"],
        "age_group": "teen", "language": "en", "els_score": 10.0,
    },
    #  Uplifting / Human Stories 
    {
        "balance_id": "up_001", "content_type": "uplifting",
        "title": "Someone Did Something Amazing Today",
        "body": (
            "A 17-year-old in Nairobi built a solar-powered water purifier "
            "from scrap metal, now serving 300 families. "
            "Human ingenuity is always at work — quietly, without going viral."
        ),
        "tags": ["human_achievement", "youth", "hope"],
        "age_group": "teen", "language": "en", "els_score": 8.0,
    },
    {
        "balance_id": "up_002", "content_type": "uplifting",
        "title": "The Science of Feeling Better",
        "body": (
            "Your brain can't distinguish between a real smile and a forced one — "
            "both trigger dopamine release. Even a 20-second micro-rest "
            "(close your eyes, take 3 slow breaths) measurably lowers cortisol."
        ),
        "tags": ["neuroscience", "wellbeing", "actionable"],
        "age_group": "teen", "language": "en", "els_score": 5.0,
    },
    {
        "balance_id": "up_003", "content_type": "uplifting",
        "title": "What's Going Right — This Week",
        "body": (
            "A coral reef restoration project in the Philippines has brought back "
            "fish populations by 40% in just 3 years. "
            "A community in Portugal ran entirely on renewable energy for a week. "
            "Small wins. Real wins."
        ),
        "tags": ["environment", "solutions", "weekly_win"],
        "age_group": "teen", "language": "en", "els_score": 7.0,
    },
    #  Breathing / Micro-Break Prompts 
    {
        "balance_id": "br_001", "content_type": "breathing",
        "title": "30-Second Reset",
        "body": (
            "Your scroll can wait. \n\n"
            "Breathe in slowly for 4 counts. \n"
            "Hold for 4 counts. \n"
            "Out for 6 counts. \n\n"
            "That's box breathing — used by Navy SEALs to reset under stress. "
            "It works in 30 seconds."
        ),
        "tags": ["breathing", "grounding", "immediate_relief"],
        "age_group": "teen", "language": "en", "els_score": 3.0,
    },
    {
        "balance_id": "br_002", "content_type": "breathing",
        "title": "You're Not the Algorithm",
        "body": (
            "The feed doesn't know how you feel — it only knows what you clicked. "
            "You're allowed to step away. Right now. For 5 minutes. "
            "The news will still be there. You matter more than the scroll."
        ),
        "tags": ["grounding", "self_compassion", "break"],
        "age_group": "teen", "language": "en", "els_score": 4.0,
    },
    #  Child-specific (age_group: child) 
    {
        "balance_id": "ch_001", "content_type": "uplifting",
        "title": "Did You Know?",
        "body": (
            "Sea otters hold hands while they sleep so they don't drift apart. "
            "Elephants comfort each other by touching with their trunks when they're sad. "
            "Kindness isn't just human."
        ),
        "tags": ["animals", "kindness", "wonder"],
        "age_group": "child", "language": "en", "els_score": 2.0,
    },
    #  Adult-specific (age_group: adult) 
    {
        "balance_id": "ad_001", "content_type": "factual_card",
        "title": "The Anxiety Spiral: What's Actually Happening",
        "body": (
            "When you doomscroll, your amygdala treats each negative headline "
            "as a survival threat. Cortisol accumulates. "
            "This isn't weakness — it's your nervous system doing its job. "
            "The fix: physical interruption. Stand up, move 10 steps, drink water."
        ),
        "tags": ["neuroscience", "adult", "actionable", "anxiety"],
        "age_group": "adult", "language": "en", "els_score": 14.0,
    },
]


class BalanceInjector:
    """
    Selects and returns curated balance content based on intervention type,
    user context, and session dedup history.

    Usage:
        injector = BalanceInjector()
        response = injector.inject(InjectRequest(...))
    """

    def __init__(self):
        self._seen_content: dict[str, set[str]] = {}  # session_id → set of seen balance_ids
        logger.info(f"BalanceInjector initialised with {len(CONTENT_LIBRARY)} content items.")

    #  Public API 

    def inject(self, request: InjectRequest) -> InjectResponse:
        """
        Select appropriate balance content for the given context.
        """
        if request.trigger_els.level.value == "CALM":
            return InjectResponse(
                injected=False,
                intervention_type=InterventionType.NONE,
                reason="ELS is CALM — no injection needed.",
            )

        intervention = self._map_els_to_intervention(request)
        selected     = self._select_content(request, intervention)

        if not selected:
            return InjectResponse(
                injected=False,
                intervention_type=intervention,
                reason="No suitable content found for this context (all shown this session).",
            )

        # Mark as seen
        self._mark_seen(request.session_id, [c.balance_id for c in selected])

        logger.info(
            f"[Injector] session={request.session_id} intervention={intervention.value} "
            f"injected={[c.balance_id for c in selected]}"
        )

        return InjectResponse(
            injected=True,
            balance_content=selected,
            intervention_type=intervention,
            reason=self._reason_message(intervention, request.platform),
        )

    def reset_session(self, session_id: str) -> None:
        """Clear seen-content history for a session."""
        self._seen_content.pop(session_id, None)

    #  Selection Logic 

    def _select_content(
        self, request: InjectRequest, intervention: InterventionType
    ) -> list[BalanceContent]:
        seen = self._seen_content.get(request.session_id, set())

        def eligible(item: dict) -> bool:
            return (
                item["age_group"] in (request.user_age_group, "teen")  # teen content is universal fallback
                and item["language"] == request.language
                and item["balance_id"] not in seen
                and item["els_score"] <= 35
            )

        pool = [item for item in CONTENT_LIBRARY if eligible(item)]

        if not pool:
            # Relax age constraint as last resort
            pool = [i for i in CONTENT_LIBRARY if i["balance_id"] not in seen and i["els_score"] <= 35]

        if not pool:
            return []

        # Intervention-specific selection strategy
        if intervention == InterventionType.HARD_STOP:
            # Always include a breathing prompt first
            breathing = [p for p in pool if p["content_type"] == "breathing"]
            others    = [p for p in pool if p["content_type"] != "breathing"]
            selected_dicts = (breathing[:1] + others[:2]) if breathing else pool[:2]

        elif intervention == InterventionType.BALANCE_INJECT:
            # Mix factual + uplifting
            factual   = [p for p in pool if p["content_type"] == "factual_card"]
            uplifting = [p for p in pool if p["content_type"] == "uplifting"]
            selected_dicts = (factual[:1] + uplifting[:1]) if (factual and uplifting) else pool[:2]

        else:  # SOFT_NUDGE
            selected_dicts = random.sample(pool, min(1, len(pool)))

        return [BalanceContent(**d) for d in selected_dicts]

    #  Helpers 

    def _map_els_to_intervention(self, request: InjectRequest) -> InterventionType:
        level = request.trigger_els.level.value
        if level == "CRITICAL":   return InterventionType.HARD_STOP
        if level == "HIGH":       return InterventionType.BALANCE_INJECT
        if level == "ELEVATED":   return InterventionType.SOFT_NUDGE
        return InterventionType.NONE

    def _mark_seen(self, session_id: str, balance_ids: list[str]) -> None:
        if session_id not in self._seen_content:
            self._seen_content[session_id] = set()
        self._seen_content[session_id].update(balance_ids)

    def _reason_message(self, intervention: InterventionType, platform: str) -> str:
        platform_label = "your feed" if platform == "unknown" else platform
        messages = {
            InterventionType.HARD_STOP:     f"SOMER detected an emotionally critical moment in {platform_label}. Taking a short breath.",
            InterventionType.BALANCE_INJECT: f"SOMER is rebalancing {platform_label} — bringing in some context and perspective.",
            InterventionType.SOFT_NUDGE:    f"Your {platform_label} is getting heavy. Here's something different.",
        }
        return messages.get(intervention, "Balance content selected.")


#  Singleton 

_injector_instance: Optional[BalanceInjector] = None

def get_balance_injector() -> BalanceInjector:
    global _injector_instance
    if _injector_instance is None:
        _injector_instance = BalanceInjector()
    return _injector_instance
