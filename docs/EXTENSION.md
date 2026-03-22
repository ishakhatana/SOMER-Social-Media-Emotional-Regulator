# SOMER Extension Guide

---

## What the Extension Does

The SOMER browser extension runs inside Chrome on YouTube and Instagram.
For every post, video, or Short that scrolls into view, it:

1. Extracts the visible text (title, caption, description, alt text)
2. Sends the text to the FastAPI server for ELS scoring (or scores locally)
3. Feeds the score into the spiral detector state machine
4. If a spiral is detected, injects a balance content card into the feed

All of this happens in under 300ms and is invisible to the user unless
the spiral detector fires.

---

## Files

```
somer-extension/
|-- manifest.json               Chrome Manifest V3 configuration
|-- background/
|   |-- service-worker.js       Badge updates, daily stats, message routing
|-- content/
|   |-- common/
|   |   |-- els-engine.js       ELS scoring (server -> ONNX -> lexicon)
|   |   |-- spiral-detector.js  Session spiral state machine
|   |   |-- balance-injector.js DOM card builder and injection
|   |-- workers/
|   |   |-- els-worker.js       ONNX Web Worker (requires ONNX export step)
|   |-- instagram.js            Instagram feed observer
|   |-- youtube.js              YouTube feed, watch page, Shorts observer
|-- popup/
|   |-- popup.html              Extension popup UI
|   |-- popup.js                Popup logic and stats rendering
|   |-- popup.css               Popup styling
|-- styles/
|   |-- overlay.css             All injected card and overlay styles
|-- data/
|   |-- balance-content.json    Curated balance content library (26 items)
|-- icons/
    |-- icon-16.png
    |-- icon-32.png
    |-- icon-48.png
    |-- icon-128.png
```

---

## Installation

See [SETUP.md](SETUP.md) for the full installation guide.

Quick version:
1. Open `chrome://extensions`
2. Enable Developer Mode
3. Click Load unpacked
4. Select the `somer-extension/` folder

---

## How Scoring Works in the Browser

### Scoring Priority

The extension tries three scoring methods in order:

**1. FastAPI Server (best accuracy)**
Sends the text to `http://localhost:8000/score`.
Uses the fine-tuned DistilBERT regression model.
Requires the Python server to be running.
Times out after 300ms to avoid blocking the feed.

**2. ONNX Web Worker (offline model)**
Runs the quantised ONNX model in a background thread.
Requires running `training/export_onnx.py` first.
The ONNX file is ~65MB and not included in the repository.

**3. JavaScript Lexicon (always available)**
Pure JavaScript dictionary-based scoring.
No server or model file required.
Less accurate on slang and sarcasm.

The extension logs which mode is active on load:
```
[SOMER ELS] Server connected [els_mode=transformer:regression]
[SOMER ELS] Worker ready [mode=lexicon]
[SOMER ELS] Server not reachable -- using lexicon fallback
```

---

## How YouTube Scoring Works

### Home Feed and Search Results

The extension uses `IntersectionObserver` to detect video cards entering
the viewport at 50% visibility. For each card it reads:
- Video title (`#video-title`)
- Channel name (`#channel-name`)
- Description snippet (`#description-text`)

### Watch Page (Currently Playing Video)

When a new video loads, the extension waits 2 seconds for the page to
settle, then reads:
- Player title (`.ytp-title-link`)
- Page `<title>` tag
- Live captions (`.captions-text span`) if captions are enabled

### YouTube Shorts

When navigating to `/shorts/VIDEO_ID`, the extension waits 1.8 seconds
then reads:
- Shorts title (`ytd-reel-video-renderer #title`)
- Description (`ytd-reel-video-renderer #description`)
- Page `<title>` as fallback

The longer wait time for Shorts allows the dynamic DOM to finish rendering.

### Autoplay Interruption

If a HARD_STOP intervention fires while on a watch page, the extension
attempts to toggle off YouTube's autoplay button. It re-enables autoplay
after 2 minutes to avoid permanently changing user settings.

---

## How Instagram Scoring Works

The extension uses `IntersectionObserver` at 60% visibility threshold.
For each `article[role="presentation"]` element it reads:
- Caption text (`._a9zs` or fallback selectors)
- Image alt text (`img[alt]:not([alt=""])`)

Instagram Reels captions use less stable selectors and may not be detected
reliably when Instagram updates their DOM.

---

## What Gets Injected and When

| Spiral State   | ELS Level | Intervention     | What appears                              |
|----------------|-----------|------------------|-------------------------------------------|
| NONE/BUILDING  | ELEVATED  | SOFT_NUDGE       | Small banner, auto-dismisses in 8 seconds |
| ACTIVE         | HIGH      | BALANCE_INJECT   | 1-2 cards before next feed item           |
| ACTIVE/SINGLE  | CRITICAL  | HARD_STOP        | Fullscreen breathing overlay + cards      |

Cards are inserted before the next feed item in the DOM -- they do not
replace or remove any existing content.

---

## The Popup

Click the SOMER icon in the Chrome toolbar to open the popup.

It shows:
- Current session average ELS score
- Number of posts scored this session
- Number of interventions fired
- Current spiral state
- Mood meter (1-5 self-reported mood)
- Settings: age group toggle, nudge enable/disable

The popup reads from `chrome.storage.local` -- no server call needed.

---

## Balance Content Library

The library is defined in `data/balance-content.json`.
It contains 26 items across 4 content types:

| Type             | Count | Purpose                                       |
|------------------|-------|-----------------------------------------------|
| factual_card     | 5     | Perspective and context                       |
| uplifting        | 4     | Positive human/animal stories                 |
| breathing        | 3     | Guided breathing exercises                    |
| video_suggestion | 14    | YouTube videos (cats, meditation, nature)     |

All items have `elsScore <= 35` to ensure injected content is calm.
Items are deduplicated within a session -- the same card is never shown
twice until all cards have been cycled through.

### Adding New Content

Edit `data/balance-content.json` and add an item following this schema:

```json
{
  "id":          "unique_id",
  "type":        "factual_card",
  "ageGroup":    "teen",
  "language":    "en",
  "elsScore":    12,
  "title":       "Card title",
  "body":        "Card body text"
}
```

For video suggestions, also include:
```json
{
  "type":        "video_suggestion",
  "category":    "cute_animals",
  "videoId":     "YouTube video ID from the URL",
  "channelName": "Channel name",
  "duration":    "3:24",
  "moodTag":     "instant_joy"
}
```

Valid `moodTag` values: `instant_joy`, `warm_fuzzy`, `calm_reset`, `deep_calm`, `wonder`

Valid `category` values: `cute_animals`, `meditation`, `nature`, `wholesome`

---

## Debugging

### Check which mode is active

Open DevTools Console on YouTube (`Cmd+Option+J`):
```
[SOMER ELS] Server connected [els_mode=transformer:regression]
```

### See ELS scores in real time

Scores are logged as content enters the viewport:
```
[SOMER YT] yt_abc123 (feed) | ELS: 18.2 (CALM) | "cooking tutorial..."
[SOMER YT] yt_xyz456 (feed) | ELS: 74.1 (HIGH) | "breaking news crisis..."
```

### Check the service worker console

Go to `chrome://extensions`, find SOMER, click "Service Worker" to open
the background script console. Shows badge updates and daily stats.

### Test a specific text manually

In the DevTools console on YouTube or Instagram:
```javascript
SOMER_ELS.score("devastating floods kill hundreds", "test_01").then(console.log)
```

### Check spiral state

```javascript
console.log(SOMER_SPIRAL.getStats())
```

### Force a reset

```javascript
SOMER_SPIRAL.reset()
SOMER_INJECTOR.resetSession()
```
