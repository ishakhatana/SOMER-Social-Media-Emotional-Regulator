# SOMER API Reference

Base URL: `http://localhost:8000`
Interactive docs: `http://localhost:8000/docs`

---

## System Endpoints

### GET /health

Returns the current status of all pipeline components.

Response:
```json
{
  "status": "healthy",
  "pipeline": {
    "els_engine":       "ready",
    "els_mode":         "transformer:regression",
    "spiral_detector":  "ready",
    "balance_injector": "ready",
    "active_sessions":  3
  }
}
```

`els_mode` values:
- `transformer:regression`   - Fine-tuned DistilBERT model active
- `transformer:classification` - SST-2 baseline active (no fine-tuned model found)
- `lexicon`                  - Pure lexicon mode (USE_TRANSFORMER=false)
- `lexicon (transformer failed)` - Transformer load error, using fallback

---

## ELS Pipeline Endpoints

### POST /score

Score a single content item through the full pipeline.
Returns the ELS score, current spiral state, and recommended intervention.

Request body:
```json
{
  "item": {
    "content_id":     "unique_post_identifier",
    "session_id":     "anonymised_user_session",
    "text":           "Post caption or video title text",
    "transcript":     "Audio transcript (optional)",
    "ocr_text":       "On-screen text via OCR (optional)",
    "content_type":   "text",
    "user_age_group": "teen",
    "language":       "en",
    "platform":       "youtube"
  }
}
```

At least one of `text`, `transcript`, or `ocr_text` must be provided.

Response:
```json
{
  "els": {
    "content_id":        "unique_post_identifier",
    "raw_score":         74.2,
    "level":             "HIGH",
    "sentiment_score":   -0.42,
    "topic_severity":    0.85,
    "intensifier_boost": 8.0,
    "dominant_emotions": ["death_disaster", "violence_conflict"],
    "latency_ms":        48.3
  },
  "spiral": {
    "session_id":               "anonymised_user_session",
    "state":                    "BUILDING",
    "consecutive_high":         2,
    "consecutive_calm":         0,
    "session_avg_els":          61.4,
    "total_posts_scored":       8,
    "intervention_count":       1,
    "recommended_intervention": "none"
  },
  "action":  "none",
  "message": "ELS 74 -- spiral building (2/3). No intervention yet."
}
```

`action` values:
- `none`           - No intervention needed
- `soft_nudge`     - Show a small banner with uplifting content
- `balance_inject` - Insert 1-2 balance content cards into feed
- `hard_stop`      - Fullscreen breathing overlay + balance cards

---

### POST /score/batch

Score up to 50 content items in a single call.
All items must share the same `session_id`.

Request body:
```json
{
  "items": [
    { "content_id": "p1", "session_id": "sess_01", "text": "Post 1 text..." },
    { "content_id": "p2", "session_id": "sess_01", "text": "Post 2 text..." }
  ]
}
```

Response:
```json
{
  "results": [...],
  "session_id": "sess_01",
  "final_spiral_state": "ACTIVE"
}
```

---

### POST /inject

Request balance content for a detected spiral event.
Called after receiving `balance_inject` or `hard_stop` from `/score`.

Request body:
```json
{
  "session_id":     "anonymised_user_session",
  "trigger_els": {
    "content_id":        "post_id",
    "raw_score":         82.0,
    "level":             "CRITICAL",
    "sentiment_score":   -0.82,
    "topic_severity":    0.85,
    "intensifier_boost": 10.0,
    "dominant_emotions": ["violence_conflict"],
    "latency_ms":        45.0
  },
  "user_age_group": "teen",
  "language":       "en",
  "platform":       "youtube"
}
```

Response:
```json
{
  "injected":          true,
  "balance_content":   [...],
  "intervention_type": "hard_stop",
  "reason":            "Critical emotional load detected. Initiating breathing prompt."
}
```

---

## Session Endpoints

### GET /session/{session_id}

Retrieve current session stats for a given session_id.

Response:
```json
{
  "session_id":      "anonymised_user_session",
  "spiral":          { ... },
  "history_size":    12,
  "avg_els_last_10": 58.4
}
```

---

### POST /session/reset

Reset a session's spiral state and seen-content history.
Use this when the user clicks "I feel better" in the popup.

Request body:
```json
{
  "session_id": "anonymised_user_session"
}
```

Response:
```json
{
  "status":     "ok",
  "session_id": "anonymised_user_session",
  "message":    "Session reset."
}
```

---

## Debug Endpoints

### POST /debug/score

Full internal breakdown of ELS scoring for a single text.
Shows exactly how each component contributed to the final score.
Use this to understand why a text scored the way it did.

Request body:
```json
{
  "text":           "bro we are so dead for forgetting the assignment hahaha",
  "session_id":     "debug",
  "user_age_group": "teen",
  "platform":       "youtube"
}
```

Response includes:
- `component_breakdown` - sentiment, topic, intensifier contributions
- `formula` - human-readable ELS calculation
- `why_no_action` - plain-English explanation if no intervention fired
- `spiral_context` - current session state

---

### POST /debug/spiral

Simulate a spiral by scoring multiple texts in sequence.
Automatically resets the session before running (when `auto_reset: true`).

Request body:
```json
{
  "texts": [
    "Devastating floods destroy entire towns, hundreds killed",
    "Horrific massacre confirmed, catastrophic violence spreading",
    "BREAKING: Catastrophic earthquake kills thousands"
  ],
  "session_id":     "spiral_test",
  "user_age_group": "teen",
  "platform":       "youtube",
  "auto_reset":     true
}
```

Response:
```json
{
  "spiral_triggered": true,
  "final_state":      "ACTIVE",
  "steps": [
    {
      "post": 1, "els_score": 87.6, "level": "CRITICAL",
      "spiral_state": "ACTIVE", "intervention": "hard_stop",
      "note": "INTERVENTION FIRED: hard_stop"
    }
  ],
  "diagnosis": "Spiral triggered at post 1. Intervention fired successfully."
}
```

---

## Environment Variables

| Variable          | Default    | Description                               |
|-------------------|------------|-------------------------------------------|
| USE_TRANSFORMER   | false      | Set true to use DistilBERT model          |
| SOMER_MODEL_PATH  | models/... | Path to fine-tuned model directory        |
| PORT              | 8000       | Server port                               |
| WORKERS           | 1          | Uvicorn worker count                      |
| ENV               | production | Set to development for hot reload         |
