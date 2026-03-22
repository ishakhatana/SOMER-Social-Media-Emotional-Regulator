"""
SOMER — DistilBERT Fine-Tuning for ELS Regression
----------------------------------------------------
Fine-tunes distilbert-base-uncased on the SOMER ELS dataset.

Task: Regression — predict ELS score 0–100 from post text.
Architecture: DistilBertForSequenceClassification(num_labels=1)
              with MSE loss for regression.

Usage:
    # Generate dataset first
    python training/generate_dataset.py

    # Then fine-tune (CPU ~ 30min, GPU ~ 5min)
    python training/finetune.py

    # Or with custom paths
    python training/finetune.py --train data/els_train.csv \
                                 --val   data/els_val.csv   \
                                 --out   models/somer_els_v1

Outputs:
    models/somer_els_v1/          ← HuggingFace model directory
    models/somer_els_v1/metrics.json
"""

import argparse
import json
import os
import csv
import numpy as np
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader
from transformers import (
    DistilBertTokenizerFast,
    DistilBertForSequenceClassification,
    get_linear_schedule_with_warmup,
)

#  Config 

@dataclass
class TrainConfig:
    model_name:     str   = "distilbert-base-uncased"
    max_length:     int   = 128       # social media posts are short
    batch_size:     int   = 16
    lr:             float = 2e-5
    epochs:         int   = 4
    warmup_ratio:   float = 0.1
    weight_decay:   float = 0.01
    dropout:        float = 0.1
    seed:           int   = 42
    device:         str   = "cuda" if torch.cuda.is_available() else "cpu"


#  Dataset 

class ELSDataset(Dataset):
    def __init__(self, csv_path: str, tokenizer, max_length: int):
        self.samples = []
        with open(csv_path, encoding='utf-8') as f:
            for row in csv.DictReader(f):
                self.samples.append({
                    'text':  row['text'],
                    'label': float(row['els_score']) / 100.0,  # normalise to [0,1]
                })
        self.tokenizer  = tokenizer
        self.max_length = max_length

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, idx):
        sample  = self.samples[idx]
        encoded = self.tokenizer(
            sample['text'],
            max_length=self.max_length,
            padding='max_length',
            truncation=True,
            return_tensors='pt',
        )
        return {
            'input_ids':      encoded['input_ids'].squeeze(0),
            'attention_mask': encoded['attention_mask'].squeeze(0),
            'label':          torch.tensor(sample['label'], dtype=torch.float),
        }


#  Model 

class ELSModel(nn.Module):
    """
    DistilBERT with a standard regression head for ELS prediction.

    Uses the built-in DistilBertForSequenceClassification(num_labels=1)
    classifier head (pre_classifier: Linear(768,768) + classifier: Linear(768,1))
    with sigmoid applied externally.

    Why standard head: HuggingFace save_pretrained/from_pretrained only
    correctly serialises standard classifier weights. Custom Sequential heads
    cause weight key mismatches on load.

    Output: sigmoid(logit) in [0, 1] → multiply by 100 for ELS score.
    """
    def __init__(self, model_name: str, dropout: float = 0.1):
        super().__init__()
        self.distilbert = DistilBertForSequenceClassification.from_pretrained(
            model_name,
            num_labels=1,
            dropout=dropout,
            attention_dropout=dropout,
        )

    def forward(self, input_ids, attention_mask):
        outputs = self.distilbert(
            input_ids=input_ids,
            attention_mask=attention_mask,
        )
        # Apply sigmoid to map raw logit → [0, 1] for regression
        return torch.sigmoid(outputs.logits.squeeze(-1))   # (batch,)


#  Metrics 

def compute_metrics(preds: np.ndarray, labels: np.ndarray) -> dict:
    """
    preds, labels: normalised [0,1]. Compute in ELS space [0,100].
    """
    p = preds  * 100
    l = labels * 100

    mae  = float(np.mean(np.abs(p - l)))
    rmse = float(np.sqrt(np.mean((p - l) ** 2)))

    # Level accuracy: did we predict the right ELS band?
    def to_level(score):
        if score <= 40:  return 0
        if score <= 65:  return 1
        if score <= 80:  return 2
        return 3

    pred_levels  = np.array([to_level(s) for s in p])
    label_levels = np.array([to_level(s) for s in l])
    level_acc    = float(np.mean(pred_levels == label_levels))

    return {'mae': mae, 'rmse': rmse, 'level_accuracy': level_acc}


#  Training Loop 

def train(
    train_csv: str,
    val_csv:   str,
    output_dir: str,
    cfg: TrainConfig = TrainConfig(),
):
    torch.manual_seed(cfg.seed)
    np.random.seed(cfg.seed)
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*60}")
    print(f"SOMER ELS Fine-Tuning")
    print(f"Model:   {cfg.model_name}")
    print(f"Device:  {cfg.device}")
    print(f"Epochs:  {cfg.epochs}")
    print(f"LR:      {cfg.lr}")
    print(f"{'='*60}\n")

    #  Tokenizer + Datasets 
    tokenizer = DistilBertTokenizerFast.from_pretrained(cfg.model_name)

    train_ds = ELSDataset(train_csv, tokenizer, cfg.max_length)
    val_ds   = ELSDataset(val_csv,   tokenizer, cfg.max_length)

    train_loader = DataLoader(train_ds, batch_size=cfg.batch_size, shuffle=True,  num_workers=0)
    val_loader   = DataLoader(val_ds,   batch_size=cfg.batch_size, shuffle=False, num_workers=0)

    print(f"Train samples: {len(train_ds)}")
    print(f"Val   samples: {len(val_ds)}\n")

    #  Model 
    model = ELSModel(cfg.model_name, cfg.dropout).to(cfg.device)

    #  Optimiser + Scheduler 
    total_steps  = len(train_loader) * cfg.epochs
    warmup_steps = int(total_steps * cfg.warmup_ratio)

    optimiser = torch.optim.AdamW(
        model.parameters(), lr=cfg.lr, weight_decay=cfg.weight_decay
    )
    scheduler = get_linear_schedule_with_warmup(
        optimiser, num_warmup_steps=warmup_steps, num_training_steps=total_steps
    )
    criterion = nn.MSELoss()

    #  Training 
    best_val_mae = float('inf')
    history      = []

    for epoch in range(1, cfg.epochs + 1):
        # Train
        model.train()
        train_losses = []
        for step, batch in enumerate(train_loader):
            input_ids      = batch['input_ids'].to(cfg.device)
            attention_mask = batch['attention_mask'].to(cfg.device)
            labels         = batch['label'].to(cfg.device)

            optimiser.zero_grad()
            preds = model(input_ids, attention_mask)
            loss  = criterion(preds, labels)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimiser.step()
            scheduler.step()

            train_losses.append(loss.item())

            if (step + 1) % 20 == 0:
                print(f"  Epoch {epoch} | Step {step+1}/{len(train_loader)} | Loss: {loss.item():.4f}")

        avg_train_loss = np.mean(train_losses)

        # Validate
        model.eval()
        val_preds, val_labels = [], []
        val_losses = []
        with torch.no_grad():
            for batch in val_loader:
                input_ids      = batch['input_ids'].to(cfg.device)
                attention_mask = batch['attention_mask'].to(cfg.device)
                labels         = batch['label'].to(cfg.device)
                preds          = model(input_ids, attention_mask)
                loss           = criterion(preds, labels)
                val_losses.append(loss.item())
                val_preds.extend(preds.cpu().numpy().tolist())
                val_labels.extend(labels.cpu().numpy().tolist())

        metrics = compute_metrics(np.array(val_preds), np.array(val_labels))
        avg_val_loss = np.mean(val_losses)

        print(f"\nEpoch {epoch} Summary:")
        print(f"  Train Loss:      {avg_train_loss:.4f}")
        print(f"  Val Loss:        {avg_val_loss:.4f}")
        print(f"  Val MAE:         {metrics['mae']:.2f} ELS points")
        print(f"  Val RMSE:        {metrics['rmse']:.2f} ELS points")
        print(f"  Level Accuracy:  {metrics['level_accuracy']*100:.1f}%\n")

        history.append({
            'epoch': epoch,
            'train_loss': avg_train_loss,
            'val_loss':   avg_val_loss,
            **metrics,
        })

        # Save best model
        if metrics['mae'] < best_val_mae:
            best_val_mae = metrics['mae']
            model.distilbert.save_pretrained(output_dir)
            tokenizer.save_pretrained(output_dir)
            print(f"   Best model saved to {output_dir} (MAE: {best_val_mae:.2f})\n")

    #  Save metrics 
    metrics_path = os.path.join(output_dir, 'training_metrics.json')
    with open(metrics_path, 'w') as f:
        json.dump({'history': history, 'best_val_mae': best_val_mae, 'config': cfg.__dict__}, f, indent=2)
    print(f"Training metrics saved to {metrics_path}")
    print(f"\nFine-tuning complete. Best Val MAE: {best_val_mae:.2f} ELS points")
    return best_val_mae


#  CLI 

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Fine-tune DistilBERT for ELS scoring')
    parser.add_argument('--train', default='data/els_train.csv')
    parser.add_argument('--val',   default='data/els_val.csv')
    parser.add_argument('--out',   default='models/somer_els_v1')
    parser.add_argument('--epochs',     type=int,   default=4)
    parser.add_argument('--batch_size', type=int,   default=16)
    parser.add_argument('--lr',         type=float, default=2e-5)
    args = parser.parse_args()

    cfg = TrainConfig(epochs=args.epochs, batch_size=args.batch_size, lr=args.lr)
    train(args.train, args.val, args.out, cfg)
