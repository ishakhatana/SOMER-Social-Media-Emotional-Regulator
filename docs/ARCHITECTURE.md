# SOMER System Architecture

---

## Overview

SOMER has two independent components that can operate together or separately:

```
+---------------------------+         +----------------------------+
|   Browser Extension       |         |   Python FastAPI Server    |
|   (somer-extension/)      |         |   (somer_els/)             |
|                           |         |                            |
|  Content Script           |  HTTP   |  /score endpoint           |
|  - Reads DOM text    ----->-------->|  - ELS Engine              |
|  - Calls /score           |         |  - Spiral Detector         |
|  - Injects cards          |<--------| - Returns score + action   |
|                           |         |                            |
|  Fallback: JS Lexicon     |         |  Fine-tuned DistilBERT     |
|  (works offline)          |         |  regression model          |
+---------------------------+         +----------------------------+
```

When the server is unreachable, the extension falls back to a JavaScript
lexicon scorer built into `els-engine.js`. This means SOMER always works,
even without the Python server running.

---

## ELS Scoring Pipeline

```
Input text (caption, title, description)
            |
            v
+---------------------------+
|  Sentiment Component      |  Weight: 55%
|  DistilBERT regression    |
|  OR lexicon fallback      |
|  Output: polarity -1 to 1 |
+---------------------------+
            |
            v
+---------------------------+
|  Topic Severity           |  Weight: 35%
|  8-category taxonomy      |
|  Pattern matching         |
|  Context negation         |
|  Output: severity 0-1     |
+---------------------------+
            |
            v
+---------------------------+
|  Intensifier Boost        |  Weight: 10%
|  Amplifying word lexicon  |
|  Structural amplifiers    |
|  (CAPS, !!, BREAKING)     |
|  Output: boost 0-20       |
+---------------------------+
            |
            v
ELS = base*0.55 + topic*100*0.35 + boost*0.10
ELS clamped to [0, 100]
```

---

## Spiral Detection State Machine

```
          single CRITICAL post
NONE -----------------------> ACTIVE
 |                               |
 | 3x consecutive HIGH           | 2x consecutive CALM
 v                               v
BUILDING -----------------> RESOLVED
 |     3rd HIGH post              |
 |                                | 3x CALM
 | CALM post                      v
 +-----------------------------> NONE


Intervention mapping:
  NONE      -> no action
  BUILDING  -> soft nudge (at 2+ high consecutive)
  ACTIVE    -> balance inject
  CRITICAL  -> hard stop (always fires, bypasses cooldown)
  RESOLVED  -> no action (feed normalised)

Cooldown: minimum 5 posts between interventions (except CRITICAL)
```

---

## Topic Taxonomy

Eight categories with severity weights. Higher weight = more impact on ELS score.

| Category              | Weight | Example triggers                         |
|-----------------------|--------|------------------------------------------|
| violence_conflict     | 0.90   | war, attack, bombing, massacre           |
| death_disaster        | 0.85   | died, flood, earthquake, wildfire        |
| mental_health_crisis  | 0.80   | suicide, hopeless, dead inside, not okay |
| hate_hostility        | 0.75   | harassment, bullying, hate, abuse        |
| climate_doom          | 0.65   | extinction, apocalypse, climate crisis   |
| health_fear           | 0.60   | pandemic, cancer, fatal, epidemic        |
| crime_violence        | 0.70   | murder, stabbing, robbery                |
| economic_anxiety      | 0.45   | recession, bankrupt, layoffs             |

Context negation: if the death_disaster pattern matches but a humour/slang
signal is also present (lol, hahaha, bruh, assignment, literally), the weight
is reduced to 20% of its original value.

Example:
  "we are so dead for being late hahaha" -> death_disaster weight: 0.85 * 0.2 = 0.17
  "BREAKING: hundreds dead in flooding"  -> death_disaster weight: 0.85 (no negator)

---

## Balance Content Injection

When an intervention fires, the injector:

1. Filters the content library (language, age group, ELS score <= 35)
2. Applies deduplication (items already shown this session are excluded)
3. Selects content by intervention type:
   - SOFT_NUDGE:     1 cute animal or uplifting video
   - BALANCE_INJECT: 1 calming video + 1 factual card
   - HARD_STOP:      breathing card + 1 meditation/nature video
4. Builds DOM cards and inserts them before the next feed item
5. Records feedback and injection events to chrome.storage.local

Content types in the library:
  - factual_card:     Context-based perspective cards
  - uplifting:        Positive human/nature stories
  - breathing:        Guided breathing exercises
  - video_suggestion: Links to YouTube videos (cats, meditation, nature)

---

## Model Architecture

The fine-tuned ELS model uses DistilBERT as its backbone:

```
Input text
    |
    v
DistilBERT Tokeniser
(WordPiece, max 128 tokens)
    |
    v
DistilBERT Encoder
(6 Transformer layers, 768 hidden dimensions)
    |
    v
[CLS] token representation (768 dims)
    |
    v
pre_classifier: Linear(768, 768) + ReLU
    |
    v
classifier: Linear(768, 1)
    |
    v
Sigmoid -> [0, 1]
    |
    v
multiply by 100 -> ELS score [0, 100]
```

Training objective: MSE loss (regression, not classification)
Labels are normalised to [0, 1] during training and de-normalised at inference.

---

## Privacy Architecture

```
Post text  -> ELS inference -> ELS number (0-100) -> aggregate trend
(never stored)               (stored locally)      (shown in popup only)

chrome.storage.local contents:
  somer_session_stats   Current session ELS stats
  somer_daily_stats     Last 30 days intervention counts
  somer_feedback        Last 200 user feedback events
  somer_injections      Last 200 injection events
  somer_settings        User preferences
  somer_mood_log        Last 90 mood meter entries

Nothing is sent to any external server.
The FastAPI server runs locally on your own machine.
```

---

## Scoring Modes (Priority Order)

1. FastAPI Server (localhost:8000) - fine-tuned DistilBERT regression
2. ONNX Web Worker - quantised model running in browser (requires export step)
3. JavaScript Lexicon - pure JS, always available, no server needed

The extension checks server availability on load and every 30 seconds.
If the server goes down mid-session, it falls back to lexicon automatically.
