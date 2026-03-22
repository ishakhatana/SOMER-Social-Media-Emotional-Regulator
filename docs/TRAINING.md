# SOMER Model Training Guide

---

## Why Fine-Tuning Matters

The default server uses DistilBERT fine-tuned on SST-2 (Stanford Sentiment Treebank).
SST-2 was trained on movie reviews and works poorly on social media content because:

- It does not understand Gen Z slang ("I'm dead lol" scores HIGH incorrectly)
- It underscores disaster content that lacks explicit sentiment words
- It has no concept of emotional harm — only positive/negative polarity

Fine-tuning on the SOMER ELS dataset teaches the model:
- Social media register and slang
- Domain-specific crisis content patterns
- The difference between humour and genuine distress
- How to output a continuous ELS score (regression) not just a binary label

---

## Training Pipeline Overview

```
Step 1: generate_dataset.py
  Creates synthetic labelled training examples
  Output: data/els_train.csv, els_val.csv, els_test.csv

Step 2: finetune.py
  Fine-tunes DistilBERT on the ELS dataset
  Output: models/somer_els_v1/

Step 3: export_onnx.py (optional)
  Exports the model to ONNX for browser deployment
  Output: somer-extension/content/workers/somer_els_quantised.onnx
```

---

## Step 1: Generate the Dataset

```bash
cd somer_els
python training/generate_dataset.py
```

The script creates 2,400 labelled examples across four ELS bands:

| Band     | ELS Range | Samples | Examples                                          |
|----------|-----------|---------|---------------------------------------------------|
| CALM     | 2 - 38    | 600     | Positive lifestyle content, slang humour          |
| ELEVATED | 42 - 63   | 600     | Mild worry, uncertainty, not-okay expressions     |
| HIGH     | 67 - 79   | 600     | Heavy news, emotional distress, disaster content  |
| CRITICAL | 82 - 98   | 600     | Extreme violence, crisis language, suicidal ideation |

The dataset uses template-based synthesis with augmentation (hashtags, emojis,
truncation) to simulate real social media variation.

IMPORTANT: Replace this synthetic dataset with clinician-labelled real social
media posts before production deployment. Target: 10,000 to 50,000 labelled examples.

---

## Step 2: Fine-tune the Model

```bash
python training/finetune.py
```

Default training configuration:
```
Model:      distilbert-base-uncased
Max length: 128 tokens (social media posts are short)
Batch size: 16
Epochs:     4
LR:         2e-5
Warmup:     10% of total steps
Dropout:    0.1
Device:     CPU (MPS on Apple Silicon, CUDA if available)
```

Expected training progress:
```
Epoch 1: Val MAE ~8 ELS points, Level Accuracy ~85%
Epoch 2: Val MAE ~6 ELS points, Level Accuracy ~99%
Epoch 3: Val MAE ~6 ELS points, Level Accuracy ~100%
Epoch 4: Val MAE ~6 ELS points, Level Accuracy ~100%
```

The best checkpoint (lowest validation MAE) is saved automatically to `models/somer_els_v1/`.

Duration estimates:
- Apple M2/M3: 15-25 minutes
- Apple M1:    30-40 minutes
- Intel Mac:   50-70 minutes
- CPU only:    varies

---

## Step 3: Verify the Model

After training, test that weights loaded correctly:

```bash
python3 -c "
from transformers import DistilBertForSequenceClassification
model = DistilBertForSequenceClassification.from_pretrained('models/somer_els_v1', num_labels=1)
keys = [k for k in model.state_dict().keys() if 'classifier' in k]
print('Classifier keys:', keys)
# Expected: ['pre_classifier.weight', 'pre_classifier.bias', 'classifier.weight', 'classifier.bias']
# If you see classifier.0, classifier.3 -- the model was saved with wrong architecture, retrain
"
```

---

## Step 4: Export to ONNX (Optional)

This step creates a quantised ONNX model for use in the browser extension
without requiring the Python server.

```bash
pip install onnx onnxruntime --break-system-packages

python training/export_onnx.py \
  --model models/somer_els_v1 \
  --out   ../somer-extension/content/workers
```

Output files:
```
somer-extension/content/workers/
  somer_els.onnx            Float32 ONNX model (~250MB)
  somer_els_quantised.onnx  INT8 quantised (~65MB)
  vocab.txt                 DistilBERT vocabulary
  tokenizer_config.json     Tokenizer configuration
  model_manifest.json       Browser worker metadata
```

After export, reload the extension in Chrome. The console will show:
```
[SOMER ELS] Worker ready [mode=onnx]
```

---

## Custom Training Configuration

Override default settings via command-line flags:

```bash
python training/finetune.py \
  --train    data/els_train.csv \
  --val      data/els_val.csv \
  --out      models/somer_els_v2 \
  --epochs   6 \
  --batch_size 32 \
  --lr       1e-5
```

---

## Improving Model Quality

The model quality is directly limited by the quality of the training data.
Steps to improve for production:

1. Collect 10,000+ real social media posts
2. Have 3-5 clinical psychologists independently assign ELS scores (0-100)
3. Take the mean score where agreement is high (inter-rater reliability > 0.7)
4. Include examples across languages (multilingual-MiniLM for multilingual support)
5. Balance the dataset: equal representation of each ELS band
6. Include edge cases: sarcasm, mixed content, slang, culturally specific idioms

---

## Understanding the Training Metrics

After each epoch the script reports:

- Train Loss: MSE loss on training set. Should decrease each epoch.
- Val Loss: MSE loss on validation set. Should decrease and stabilise.
- Val MAE: Mean Absolute Error in ELS points. Under 10 is good, under 7 is excellent.
- Level Accuracy: What percentage of validation posts landed in the correct band
  (CALM/ELEVATED/HIGH/CRITICAL). This is the most important metric for SOMER.
  Target: 85%+. Achieving 100% on validation does not mean the model is perfect --
  the synthetic validation set is limited. Real-world accuracy will be lower.
