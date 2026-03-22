"""
SOMER ELS Pipeline — Data Schemas
All Pydantic v2 models for request/response contracts across the pipeline.
"""

from __future__ import annotations
from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field, model_validator


#  Enums 

class ContentType(str, Enum):
    TEXT      = "text"
    VIDEO     = "video"
    IMAGE     = "image"
    DM        = "dm"

class ELSLevel(str, Enum):
    CALM     = "CALM"       # 0–40
    ELEVATED = "ELEVATED"   # 41–65
    HIGH     = "HIGH"       # 66–80
    CRITICAL = "CRITICAL"   # 81–100

class SpiralState(str, Enum):
    NONE     = "NONE"
    BUILDING = "BUILDING"   # 1–2 high-ELS posts seen
    ACTIVE   = "ACTIVE"     # spiral triggered
    RESOLVED = "RESOLVED"   # back to calm

class InterventionType(str, Enum):
    NONE           = "none"
    SOFT_NUDGE     = "soft_nudge"       # ELEVATED: gentle prompt
    BALANCE_INJECT = "balance_inject"   # HIGH: inject uplifting content
    HARD_STOP      = "hard_stop"        # CRITICAL: mood meter + inject


#  Core Content Item 

class ContentItem(BaseModel):
    """A single piece of feed content to be scored."""
    content_id:   str         = Field(..., description="Unique ID from host platform")
    session_id:   str         = Field(..., description="User session identifier (anonymised)")
    content_type: ContentType = Field(default=ContentType.TEXT)
    text:         Optional[str] = Field(None, description="Caption / transcript / body text")
    transcript:   Optional[str] = Field(None, description="Audio transcript (video content)")
    ocr_text:     Optional[str] = Field(None, description="On-screen text via OCR")
    user_age_group: str       = Field(default="teen", description="child | teen | adult")
    language:     str         = Field(default="en", description="ISO 639-1 language code")
    platform:     str         = Field(default="unknown", description="instagram | youtube | other")

    @model_validator(mode="after")
    def at_least_one_text_field(self) -> ContentItem:
        if not any([self.text, self.transcript, self.ocr_text]):
            raise ValueError("At least one of text, transcript, or ocr_text must be provided.")
        return self

    def combined_text(self) -> str:
        """Merge all text modalities into a single string for inference."""
        parts = filter(None, [self.text, self.transcript, self.ocr_text])
        return " ".join(parts).strip()


#  ELS Score 

class ELSScore(BaseModel):
    """Output of the ELS Engine for a single content item."""
    content_id:       str
    raw_score:        float = Field(..., ge=0, le=100, description="ELS 0–100")
    level:            ELSLevel
    sentiment_score:  float = Field(..., ge=-1, le=1,  description="Polarity: -1 (very negative) to +1 (very positive)")
    topic_severity:   float = Field(..., ge=0,  le=1,  description="Topic danger weight 0–1")
    intensifier_boost:float = Field(..., ge=0,  le=20, description="Extra ELS from linguistic intensifiers")
    dominant_emotions: list[str] = Field(default_factory=list, description="Top detected emotions")
    latency_ms:       float = Field(default=0.0)

    @classmethod
    def from_components(
        cls,
        content_id: str,
        sentiment: float,
        topic_severity: float,
        intensifier_boost: float,
        dominant_emotions: list[str],
        latency_ms: float = 0.0,
        raw_override: float = None,
    ) -> ELSScore:
        if raw_override is not None:
            raw = max(0.0, min(100.0, raw_override))
        else:
            base = (1.0 - sentiment) / 2.0 * 100.0
            raw  = base * 0.55 + topic_severity * 100.0 * 0.35 + intensifier_boost * 0.10
            raw  = max(0.0, min(100.0, raw))
        level   = cls._score_to_level(raw)
        return cls(
            content_id=content_id,
            raw_score=round(raw, 2),
            level=level,
            sentiment_score=round(sentiment, 4),
            topic_severity=round(topic_severity, 4),
            intensifier_boost=round(intensifier_boost, 2),
            dominant_emotions=dominant_emotions,
            latency_ms=round(latency_ms, 2),
        )

    @staticmethod
    def _score_to_level(score: float) -> ELSLevel:
        if score <= 40:   return ELSLevel.CALM
        if score <= 65:   return ELSLevel.ELEVATED
        if score <= 80:   return ELSLevel.HIGH
        return ELSLevel.CRITICAL


#  Spiral State 

class SpiralStatus(BaseModel):
    """Current spiral state for a user session."""
    session_id:          str
    state:               SpiralState
    consecutive_high:    int   = Field(default=0, description="Consecutive HIGH/CRITICAL posts seen")
    consecutive_calm:    int   = Field(default=0, description="Consecutive CALM posts since spiral")
    session_avg_els:     float = Field(default=0.0)
    total_posts_scored:  int   = Field(default=0)
    intervention_count:  int   = Field(default=0)
    recommended_intervention: InterventionType = InterventionType.NONE


#  Balance Content 

class BalanceContent(BaseModel):
    """A piece of curated uplifting content selected for injection."""
    balance_id:   str
    title:        str
    body:         str
    content_type: str         = "factual_card"   # factual_card | uplifting | breathing
    source_url:   Optional[str] = None
    age_group:    str         = "teen"
    language:     str         = "en"
    els_score:    float       = Field(..., le=35, description="Must be ≤ 35 to qualify as balance content")
    tags:         list[str]   = Field(default_factory=list)


#  API Request / Response Models 

class ScoreRequest(BaseModel):
    item: ContentItem

class ScoreResponse(BaseModel):
    els:     ELSScore
    spiral:  SpiralStatus
    action:  InterventionType
    message: str

class BatchScoreRequest(BaseModel):
    items: list[ContentItem] = Field(..., min_length=1, max_length=50)

class BatchScoreResponse(BaseModel):
    results:    list[ScoreResponse]
    session_id: str
    final_spiral_state: SpiralState

class InjectRequest(BaseModel):
    session_id:  str
    trigger_els: ELSScore
    user_age_group: str = "teen"
    language:    str   = "en"
    platform:    str   = "unknown"

class InjectResponse(BaseModel):
    injected:         bool
    balance_content:  Optional[list[BalanceContent]] = None
    intervention_type: InterventionType
    reason:           str

class SessionResetRequest(BaseModel):
    session_id: str

class SessionStatsResponse(BaseModel):
    session_id:         str
    spiral:             SpiralStatus
    history_size:       int
    avg_els_last_10:    float
