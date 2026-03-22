<<<<<<< HEAD
# SOMER — SOcial Media Emotional Regulator

A real-time emotional load detection and feed rebalancing system for Instagram and YouTube.
SOMER scores every piece of content in a user's feed, detects negativity spirals, and
injects curated calming content before the spiral takes hold.

---

## Repository Structure

```
somer/
|
|-- somer_els/                  Python FastAPI pipeline (server-side ELS scoring)
|   |-- models/
|   |   |-- schemas.py          Pydantic data models for all API contracts
|   |   |-- els_engine.py       Emotion Load Scoring engine (transformer + lexicon)
|   |   |-- spiral_detector.py  Session-level spiral state machine
|   |   |-- balance_injector.py Balance content selection and injection logic
|   |-- training/
|   |   |-- generate_dataset.py Synthetic ELS training dataset generator
|   |   |-- finetune.py         DistilBERT fine-tuning script
|   |   |-- export_onnx.py      ONNX export and INT8 quantisation
|   |-- tests/
|   |   |-- test_pipeline.py    Full test suite (29 tests)
|   |-- main.py                 FastAPI application and all endpoints
|   |-- requirements.txt        Python dependencies
|
|-- somer-extension/            Chrome browser extension (Manifest V3)
|   |-- background/
|   |   |-- service-worker.js   Extension background worker
|   |-- content/
|   |   |-- common/
|   |   |   |-- els-engine.js   Browser ELS scoring (server-first, lexicon fallback)
|   |   |   |-- spiral-detector.js  Session spiral state machine (JavaScript)
|   |   |   |-- balance-injector.js DOM card injection and video suggestions
|   |   |-- workers/
|   |   |   |-- els-worker.js   ONNX Web Worker for on-device inference
|   |   |-- instagram.js        Instagram feed observer and pipeline runner
|   |   |-- youtube.js          YouTube feed and Shorts observer
|   |-- popup/
|   |   |-- popup.html          Extension popup UI
|   |   |-- popup.js            Popup logic, session stats, mood meter
|   |   |-- popup.css           Popup styles
|   |-- styles/
|   |   |-- overlay.css         Card, nudge, overlay, and modal styles
|   |-- data/
|   |   |-- balance-content.json  Curated balance content library
|   |-- manifest.json           Chrome Manifest V3 configuration
|
|-- docs/
    |-- SETUP.md                Step-by-step setup for all components
    |-- ARCHITECTURE.md         Full system architecture explanation
    |-- API.md                  FastAPI endpoint reference
    |-- EXTENSION.md            Extension installation and usage guide
    |-- TRAINING.md             Model training and fine-tuning guide
    |-- SELECTORS.md            DOM selector update guide for platform changes
```

---

## Quick Start

### 1. Run the Python pipeline

```bash
cd somer_els
python3 -m venv somer-env
source somer-env/bin/activate        # Windows: somer-env\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Open `http://localhost:8000/docs` to access the Swagger UI.

### 2. Install the browser extension

1. Open Chrome and navigate to `chrome://extensions`
2. Enable **Developer Mode** (top-right toggle)
3. Click **Load unpacked** and select the `somer-extension/` folder
4. Navigate to `youtube.com` or `instagram.com`

### 3. Connect extension to the server

With the server running on port 8000, the extension automatically detects it:

```
Open YouTube -> DevTools Console (Cmd+Option+J)
Expected: [SOMER ELS] Server connected [els_mode=transformer:regression]
```

---

## How It Works

```
User scrolls YouTube or Instagram
           |
           v
Content script reads post text
(title, caption, description, alt text)
           |
           v
ELS Engine scores the text (0-100)
  - Sentiment polarity
  - Topic severity (8 categories)
  - Linguistic intensifiers
           |
           v
Spiral Detector updates session state
  NONE -> BUILDING (1-2 high posts)
       -> ACTIVE   (3rd consecutive high, or any critical)
       -> RESOLVED (2 consecutive calm posts)
           |
    ACTIVE or CRITICAL?
           |
           YES -> Balance Injector selects content
                  (cute animals, meditation, factual context)
                  and inserts a card into the feed DOM
```

---

## ELS Score Levels

| Level    | Score Range | Meaning                          | Action         |
|----------|-------------|----------------------------------|----------------|
| CALM     | 0 - 40      | Normal content                   | No action      |
| ELEVATED | 41 - 65     | Mildly concerning content        | Soft nudge     |
| HIGH     | 66 - 80     | Heavy news, distress signals     | Balance inject |
| CRITICAL | 81 - 100    | Crisis content, extreme language | Hard stop      |

---

## Documentation

See the `docs/` folder for detailed guides:

- [Setup Guide](docs/SETUP.md) — complete installation for all components
- [Architecture](docs/ARCHITECTURE.md) — how the system works end to end
- [API Reference](docs/API.md) — all FastAPI endpoints
- [Extension Guide](docs/EXTENSION.md) — browser extension details
- [Training Guide](docs/TRAINING.md) — fine-tuning the ELS model
- [Selector Updates](docs/SELECTORS.md) — what to do when YouTube/Instagram change their DOM

---

## Privacy

- All ELS inference runs on-device (browser) or on a local server you control
- No post content ever leaves your device
- Only aggregate ELS scores (a number 0-100) are stored locally
- No PII is collected at any point
- All data is stored in `chrome.storage.local` only

---

## License

MIT License. See `LICENSE` for details.
=======
# SOMER-Social-Media-Emotional-Regulator
SOMER detects emotional overload in your social media feed in real time. It scores every post, identifies negativity spirals before they take hold, and quietly replaces heavy content with calming videos, breathing prompts, and perspective — right inside your feed. No app to download. No data leaves your device.
>>>>>>> 76be5ee (Initial commit)
