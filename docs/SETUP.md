# SOMER Setup Guide

Complete step-by-step instructions for setting up all components of the SOMER system.

---

## Prerequisites

| Requirement   | Version   | Notes                                    |
|---------------|-----------|------------------------------------------|
| Python        | 3.10+     | 3.11 recommended                         |
| Chrome        | 114+      | Manifest V3 support required             |
| Node.js       | Optional  | Only needed for ONNX export              |

---

## Part 1 — Python Pipeline Setup

### Step 1: Create a virtual environment

```bash
cd somer_els
python3.11 -m venv somer-env
```

Activate it:

```bash
# macOS / Linux
source somer-env/bin/activate

# Windows
somer-env\Scripts\activate
```

You will see `(somer-env)` at the start of your terminal prompt.

### Step 2: Install dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

This installs FastAPI, PyTorch, HuggingFace Transformers, and all dependencies.
On first run it takes 3-5 minutes.

### Step 3: Verify installation

```bash
python -m pytest tests/test_pipeline.py -v
```

Expected output: `29 passed`

### Step 4: Start the server

```bash
# Lexicon mode (fast, no model download)
uvicorn main:app --reload --port 8000

# Transformer mode (downloads DistilBERT on first run, ~270MB)
USE_TRANSFORMER=true uvicorn main:app --reload --port 8000
```

### Step 5: Verify the server

Open `http://localhost:8000/health` in your browser.

Expected response:
```json
{
  "status": "healthy",
  "pipeline": {
    "els_mode": "transformer:regression"
  }
}
```

---

## Part 2 — Train the Fine-Tuned Model (Optional but Recommended)

Without fine-tuning, the server uses the SST-2 sentiment baseline.
After fine-tuning, it uses a domain-specific ELS regression model.

### Step 1: Generate training data

```bash
cd somer_els
python training/generate_dataset.py
```

Output:
```
train: 1920 rows -> data/els_train.csv
val:   240  rows -> data/els_val.csv
test:  240  rows -> data/els_test.csv
```

### Step 2: Run fine-tuning

```bash
python training/finetune.py
```

Expected output after 4 epochs:
```
Fine-tuning complete. Best Val MAE: 5.86 ELS points
Best model saved to models/somer_els_v1/
```

Duration: approximately 25-45 minutes on Apple Silicon or modern CPU.

### Step 3: Verify the model loaded

Restart the server and check health:

```bash
USE_TRANSFORMER=true uvicorn main:app --reload --port 8000
```

Health endpoint should now show:
```json
{
  "els_mode": "transformer:regression"
}
```

---

## Part 3 — Browser Extension Setup

### Step 1: Open Chrome extension manager

Navigate to `chrome://extensions` in the Chrome address bar.

### Step 2: Enable Developer Mode

Click the toggle in the top-right corner labeled **Developer mode**.
Three new buttons will appear: Load unpacked, Pack extension, Update.

### Step 3: Load the extension

Click **Load unpacked** and select the `somer-extension/` folder from this repository.

The SOMER card will appear in your extension list:
```
SOMER - SOcial Media Emotional Regulator
ID: [auto-generated]
Inspect views: Service Worker
```

### Step 4: Pin the extension

Click the puzzle-piece icon in the Chrome toolbar.
Find SOMER and click the pin icon to keep it visible.

### Step 5: Connect to the server

Make sure the Python server is running on port 8000.
Navigate to `youtube.com` and open DevTools (Cmd+Option+J on Mac, F12 on Windows).

You should see:
```
[SOMER YouTube] Content script initialised.
[SOMER ELS] Server connected [els_mode=transformer:regression]
```

If you see `[SOMER ELS] Server not reachable`, ensure the server is running and
CORS is configured correctly (see `main.py` middleware section).

### Step 6: Test it

Scroll through YouTube. Watch the console for ELS scores:
```
[SOMER YT] yt_abc123 (feed) | ELS: 18.2 (CALM) | "cooking tutorial..."
[SOMER YT] yt_xyz456 (feed) | ELS: 74.1 (HIGH) | "breaking news..."
```

To trigger a spiral manually, go to:
```
youtube.com/results?search_query=breaking+news+disaster
```

After 3 consecutive high-scoring video titles, a SOMER balance card will appear in the feed.

---

## Part 4 — Reloading After Code Changes

After editing any extension file:

1. Go to `chrome://extensions`
2. Find SOMER
3. Click the refresh icon (circular arrow) on the SOMER card
4. Refresh the YouTube or Instagram tab

After editing any Python file:
The `--reload` flag in uvicorn automatically picks up changes when you save.

---

## Troubleshooting

### "Transformer failed to load"

Check the health endpoint: `http://localhost:8000/health`

If `els_mode` shows `lexicon (transformer failed)`, the model weights have a mismatch.
Solution: delete the model folder and retrain:

```bash
rm -rf somer_els/models/somer_els_v1
python training/generate_dataset.py
python training/finetune.py
```

### "Server not reachable" in extension console

Check that:
1. The server is running on port 8000
2. The CORS middleware in `main.py` includes `allow_origin_regex=r"chrome-extension://.*"`
3. `http://localhost/*` is in `host_permissions` in `manifest.json`

### Extension not showing in Chrome

Ensure you selected the `somer-extension/` folder itself (not a file inside it) when
clicking Load unpacked. The folder must contain `manifest.json` at its root.

### "SyntaxError: Unexpected token" in balance-content.json

JSON does not support comments. The file must contain only valid JSON syntax.
Validate with: `python3 -c "import json; json.load(open('data/balance-content.json'))"`

### Tests failing

Ensure you are inside the virtual environment:
```bash
source somer-env/bin/activate
python -m pytest tests/test_pipeline.py -v
```
