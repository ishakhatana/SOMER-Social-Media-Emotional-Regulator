"""
SOMER — ONNX Export & Quantisation
-------------------------------------
Exports the fine-tuned ELS model to ONNX format and applies
INT8 dynamic quantisation for browser deployment.

Pipeline:
  PyTorch model → ONNX → INT8 quantised ONNX → browser Web Worker

Usage:
    python training/export_onnx.py \
        --model models/somer_els_v1 \
        --out   somer-extension/content/workers/somer_els.onnx

Output files:
    somer_els.onnx           ← float32 ONNX (~250MB)
    somer_els_quantised.onnx ← INT8 quantised (~65MB)
    tokenizer_config.json    ← for browser tokenizer
    vocab.txt                ← DistilBERT vocab
"""

import argparse
import json
import os
import shutil
from pathlib import Path

import torch
import numpy as np


def export_to_onnx(model_dir: str, output_path: str) -> None:
    from transformers import DistilBertTokenizerFast, DistilBertForSequenceClassification
    import torch.nn as nn

    print(f"Loading model from {model_dir}...")
    tokenizer = DistilBertTokenizerFast.from_pretrained(model_dir)
    model     = DistilBertForSequenceClassification.from_pretrained(model_dir, num_labels=1)
    model.eval()

    # Dummy input for tracing
    dummy_text = "Example social media post for ELS scoring"
    encoded    = tokenizer(
        dummy_text,
        max_length=128,
        padding='max_length',
        truncation=True,
        return_tensors='pt',
    )

    input_ids      = encoded['input_ids']
    attention_mask = encoded['attention_mask']

    print(f"Exporting to ONNX: {output_path}")
    torch.onnx.export(
        model,
        (input_ids, attention_mask),
        output_path,
        input_names=['input_ids', 'attention_mask'],
        output_names=['logits'],
        dynamic_axes={
            'input_ids':      {0: 'batch_size', 1: 'sequence'},
            'attention_mask': {0: 'batch_size', 1: 'sequence'},
            'logits':         {0: 'batch_size'},
        },
        opset_version=13,
        do_constant_folding=True,
    )

    size_mb = os.path.getsize(output_path) / (1024 * 1024)
    print(f"  ONNX export complete: {size_mb:.1f} MB")
    return tokenizer


def quantise_onnx(input_path: str, output_path: str) -> None:
    try:
        from onnxruntime.quantization import quantize_dynamic, QuantType
        print(f"Applying INT8 dynamic quantisation...")
        quantize_dynamic(
            model_input=input_path,
            model_output=output_path,
            weight_type=QuantType.QInt8,
            optimize_model=True,
        )
        size_mb = os.path.getsize(output_path) / (1024 * 1024)
        print(f"  Quantised model: {size_mb:.1f} MB")
    except ImportError:
        print("  onnxruntime not installed — skipping quantisation.")
        print("  Install with: pip install onnxruntime --break-system-packages")
        shutil.copy(input_path, output_path)


def verify_onnx(model_path: str, tokenizer) -> None:
    try:
        import onnxruntime as ort
        print(f"\nVerifying ONNX model: {model_path}")
        sess = ort.InferenceSession(model_path, providers=['CPUExecutionProvider'])

        test_cases = [
            ("Just had the most amazing coffee and sunrise this morning", "CALM"),
            ("BREAKING: Devastating earthquake kills hundreds. Catastrophic scenes.", "HIGH/CRITICAL"),
        ]
        for text, expected_band in test_cases:
            from transformers import DistilBertTokenizerFast
            encoded = tokenizer(text, max_length=128, padding='max_length', truncation=True, return_tensors='np')
            outputs = sess.run(
                ['logits'],
                {'input_ids': encoded['input_ids'], 'attention_mask': encoded['attention_mask']}
            )
            els = float(outputs[0][0]) * 100  # de-normalise
            print(f"  '{text[:50]}...'")
            print(f"  → ELS: {els:.1f} (expected: {expected_band})")
        print("  Verification complete.\n")
    except ImportError:
        print("  onnxruntime not available for verification.")


def copy_tokenizer_files(model_dir: str, output_dir: str) -> None:
    """Copy tokenizer files needed by the browser-side tokenizer."""
    files_needed = ['vocab.txt', 'tokenizer_config.json', 'tokenizer.json']
    for fname in files_needed:
        src = os.path.join(model_dir, fname)
        dst = os.path.join(output_dir, fname)
        if os.path.exists(src):
            shutil.copy(src, dst)
            print(f"  Copied {fname} → {output_dir}")


def create_model_manifest(output_dir: str, model_name: str) -> None:
    """Create a manifest.json for the browser worker to load."""
    manifest = {
        "version":       "1.0",
        "model_file":    f"{model_name}.onnx",
        "max_length":    128,
        "els_min":       0,
        "els_max":       100,
        "levels": {
            "CALM":     [0,  40],
            "ELEVATED": [41, 65],
            "HIGH":     [66, 80],
            "CRITICAL": [81, 100],
        }
    }
    path = os.path.join(output_dir, 'model_manifest.json')
    with open(path, 'w') as f:
        json.dump(manifest, f, indent=2)
    print(f"  Model manifest → {path}")


#  Main 

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', default='models/somer_els_v1',
                        help='Path to fine-tuned HuggingFace model directory')
    parser.add_argument('--out',   default='somer-extension/content/workers',
                        help='Output directory for ONNX files')
    args = parser.parse_args()

    Path(args.out).mkdir(parents=True, exist_ok=True)

    onnx_path   = os.path.join(args.out, 'somer_els.onnx')
    quant_path  = os.path.join(args.out, 'somer_els_quantised.onnx')

    # 1. Export to ONNX
    tokenizer = export_to_onnx(args.model, onnx_path)

    # 2. Quantise
    quantise_onnx(onnx_path, quant_path)

    # 3. Verify
    verify_onnx(quant_path, tokenizer)

    # 4. Copy tokenizer vocab for browser
    copy_tokenizer_files(args.model, args.out)

    # 5. Create manifest
    create_model_manifest(args.out, 'somer_els_quantised')

    print(f"\n Export complete. Files in {args.out}/")
    print("  Next: Load somer_els_quantised.onnx in the browser Web Worker via ONNX Runtime Web")
