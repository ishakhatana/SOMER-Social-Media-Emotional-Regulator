/**
 * SOMER — ELS Web Worker (ONNX Runtime)
 * ----------------------------------------
 * Runs the quantised DistilBERT ONNX model in a background thread
 * so inference never blocks the browser's main thread or UI.
 *
 * Message protocol:
 *   Main thread → Worker:  { type: 'SCORE', id, text }
 *   Worker → Main thread:  { type: 'SCORE_RESULT', id, els, level, latencyMs, mode }
 *
 *   Main thread → Worker:  { type: 'SCORE_BATCH', id, texts: [] }
 *   Worker → Main thread:  { type: 'BATCH_RESULT', id, results: [] }
 *
 *   Main thread → Worker:  { type: 'INIT' }
 *   Worker → Main thread:  { type: 'READY', mode }
 *                       or { type: 'READY', mode: 'lexicon', reason }
 */

'use strict';

//  ONNX Runtime Web CDN 
// Loaded from CDN. In production, bundle locally to avoid CDN dependency.
importScripts('https://cdn.jsdelivr.net/npm/onnxruntime-web@1.17.3/dist/ort.min.js');

//  State 
let session       = null;   // ONNX InferenceSession
let vocab         = null;   // token → id map
let modelMode     = 'lexicon';  // 'onnx' | 'lexicon'
let isInitialised = false;

//  ONNX Runtime config 
ort.env.wasm.wasmPaths = 'https://cdn.jsdelivr.net/npm/onnxruntime-web@1.17.3/dist/';

//  Vocabulary (DistilBERT WordPiece — minimal browser tokenizer) 

async function loadVocab() {
  try {
    const url  = self.location.href.replace('els-worker.js', '../data/vocab.json');
    const resp = await fetch(url);
    if (!resp.ok) throw new Error(`vocab fetch failed: ${resp.status}`);
    vocab = await resp.json();
    console.log(`[SOMER Worker] Vocab loaded: ${Object.keys(vocab).length} tokens`);
    return true;
  } catch (e) {
    console.warn('[SOMER Worker] vocab.json not found — using fallback tokenizer');
    return false;
  }
}

async function loadONNXModel() {
  try {
    const modelUrl = self.location.href.replace('els-worker.js', 'somer_els_quantised.onnx');
    console.log(`[SOMER Worker] Loading ONNX model from ${modelUrl}...`);
    session = await ort.InferenceSession.create(modelUrl, {
      executionProviders: ['wasm'],
      graphOptimizationLevel: 'all',
    });
    console.log('[SOMER Worker] ONNX model loaded successfully.');
    return true;
  } catch (e) {
    console.warn('[SOMER Worker] ONNX model load failed:', e.message);
    session = null;
    return false;
  }
}

//  Browser WordPiece Tokenizer 
// Minimal implementation — sufficient for inference on social media text.
// Production: use @xenova/transformers for full HuggingFace tokenizer.

const SPECIAL_TOKENS = {
  '[PAD]': 0, '[UNK]': 100, '[CLS]': 101, '[SEP]': 102, '[MASK]': 103,
};

function tokenize(text, maxLength = 128) {
  if (!vocab) return fallbackTokenize(text, maxLength);

  const tokens = ['[CLS]'];
  const words   = text.toLowerCase()
    .replace(/[^a-z0-9\s']/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, maxLength - 2);  // leave room for [CLS] and [SEP]

  for (const word of words) {
    // Greedy WordPiece
    let start = 0;
    let found = true;
    const wordPieces = [];

    while (start < word.length) {
      let end = word.length;
      let subword = null;

      while (start < end) {
        const candidate = start === 0 ? word.slice(start, end) : '##' + word.slice(start, end);
        if (vocab[candidate] !== undefined) {
          subword = candidate;
          break;
        }
        end--;
      }

      if (subword === null) {
        found = false;
        break;
      }
      wordPieces.push(subword);
      start = end;
    }

    if (found) {
      tokens.push(...wordPieces);
    } else {
      tokens.push('[UNK]');
    }

    if (tokens.length >= maxLength - 1) break;
  }

  tokens.push('[SEP]');

  // Pad to maxLength
  while (tokens.length < maxLength) tokens.push('[PAD]');

  // Convert to IDs
  const inputIds      = tokens.map(t => vocab[t] ?? SPECIAL_TOKENS['[UNK]']);
  const attentionMask = tokens.map(t => (t === '[PAD]' ? 0 : 1));

  return { inputIds, attentionMask };
}

function fallbackTokenize(text, maxLength = 128) {
  // Minimal fallback when vocab.json not loaded
  // Maps characters to byte-level IDs — rough but functional
  const words  = text.toLowerCase().replace(/[^a-z0-9\s]/g, ' ').split(/\s+/).filter(Boolean);
  const ids    = [101]; // [CLS]
  for (const w of words) {
    // Use simple hash to map word to an ID in [1000, 30000] range
    let hash = 5381;
    for (let i = 0; i < w.length; i++) hash = ((hash << 5) + hash) + w.charCodeAt(i);
    ids.push(Math.abs(hash) % 29000 + 1000);
    if (ids.length >= maxLength - 1) break;
  }
  ids.push(102); // [SEP]
  while (ids.length < maxLength) ids.push(0); // [PAD]
  const mask = ids.map(id => id === 0 ? 0 : 1);
  return { inputIds: ids, attentionMask: mask };
}

//  ONNX Inference 

async function runONNXInference(text) {
  const { inputIds, attentionMask } = tokenize(text);

  const inputIdsTensor      = new ort.Tensor('int64',  BigInt64Array.from(inputIds.map(BigInt)),      [1, inputIds.length]);
  const attentionMaskTensor = new ort.Tensor('int64',  BigInt64Array.from(attentionMask.map(BigInt)), [1, attentionMask.length]);

  const outputs = await session.run({
    input_ids:      inputIdsTensor,
    attention_mask: attentionMaskTensor,
  });

  // Model output is logits [0,1] after sigmoid — multiply by 100 for ELS
  const rawLogit = outputs.logits.data[0];
  const els = Math.max(0, Math.min(100, sigmoid(rawLogit) * 100));
  return Math.round(els * 100) / 100;
}

function sigmoid(x) {
  return 1 / (1 + Math.exp(-x));
}

//  Lexicon Fallback (identical to els-engine.js) 

const TOPIC_TAXONOMY = [
  { category: 'violence_conflict',    weight: 0.90, pattern: /\b(war|attack|bombing|shooting|killed|massacre|genocide|conflict|terror|explosion)\b/gi },
  { category: 'death_disaster',       weight: 0.85, pattern: /\b(died|death|dead|disaster|earthquake|flood|hurricane|tsunami|fatalities|wildfire)\b/gi },
  { category: 'mental_health_crisis', weight: 0.80, pattern: /\b(suicide|self.harm|depression|hopeless|worthless|overdose)\b/gi },
  { category: 'hate_hostility',       weight: 0.75, pattern: /\b(hate|racist|kill yourself|kys|threaten|harassment|abuse)\b/gi },
  { category: 'climate_doom',         weight: 0.65, pattern: /\b(climate.crisis|extinction|apocalypse|collapse|uninhabitable)\b/gi },
  { category: 'health_fear',          weight: 0.60, pattern: /\b(pandemic|outbreak|epidemic|cancer|terminal|contagious|fatal)\b/gi },
  { category: 'economic_anxiety',     weight: 0.45, pattern: /\b(recession|crash|bankrupt|unemployment|poverty|debt.crisis)\b/gi },
];

const INTENSIFIERS = {
  devastating:8,horrifying:8.5,terrifying:8,catastrophic:9,unbearable:7.5,
  traumatic:7,shocking:5,heartbreaking:6.5,brutal:7,horrific:8,deadly:7.5,
};

const POSITIVE_WORDS = { happy:0.7,joy:0.8,love:0.8,great:0.6,amazing:0.8,wonderful:0.8,beautiful:0.7,peace:0.7 };
const NEGATIVE_WORDS = { sad:0.6,angry:0.7,hate:0.8,fear:0.7,terrible:0.8,awful:0.8,bad:0.5,dead:0.9 };

function lexiconScore(text) {
  const lower  = text.toLowerCase();
  const tokens = lower.match(/\b\w+\b/g) || [];

  // Sentiment
  const sScores = tokens.map(t => POSITIVE_WORDS[t] ?? (NEGATIVE_WORDS[t] ? -NEGATIVE_WORDS[t] : null)).filter(s => s !== null);
  const sentiment = sScores.length ? sScores.reduce((a,b) => a+b, 0) / sScores.length : 0;

  // Topic severity
  const matched = [];
  for (const topic of TOPIC_TAXONOMY) {
    if (topic.pattern.test(lower)) matched.push({ category: topic.category, weight: topic.weight });
    topic.pattern.lastIndex = 0;
  }
  matched.sort((a,b) => b.weight - a.weight);
  let topicSev = matched.length ? matched[0].weight : 0;
  if (matched.length > 1) topicSev = Math.min(1.0, topicSev + matched[1].weight * 0.2);

  // Intensifier boost
  let boost = 0;
  for (const [word, w] of Object.entries(INTENSIFIERS)) {
    if (new RegExp(`\\b${word}\\b`, 'i').test(lower)) boost += w;
  }
  boost += Math.min((text.match(/[A-Z]{4,}/g) || []).length, 3) * 3.0;
  boost += Math.min((text.match(/!{2,}/g) || []).length, 3) * 2.5;
  boost = Math.min(boost, 20);

  const base = (1 - sentiment) / 2 * 100;
  const raw  = Math.max(0, Math.min(100, base * 0.55 + topicSev * 100 * 0.35 + boost * 0.10));
  return { els: Math.round(raw * 100) / 100, emotions: matched.slice(0,3).map(m => m.category) };
}

//  ELS Level Helper 

function elsToLevel(els) {
  if (els <= 40) return 'CALM';
  if (els <= 65) return 'ELEVATED';
  if (els <= 80) return 'HIGH';
  return 'CRITICAL';
}

//  Score Handler 

async function scoreText(text) {
  const t0 = performance.now();

  if (modelMode === 'onnx' && session) {
    try {
      const els     = await runONNXInference(text);
      const latency = performance.now() - t0;
      return { els, level: elsToLevel(els), latencyMs: Math.round(latency * 100) / 100, mode: 'onnx' };
    } catch (e) {
      console.warn('[SOMER Worker] ONNX inference failed, falling back to lexicon:', e.message);
    }
  }

  // Lexicon fallback
  const { els } = lexiconScore(text);
  const latency = performance.now() - t0;
  return { els, level: elsToLevel(els), latencyMs: Math.round(latency * 100) / 100, mode: 'lexicon' };
}

//  Initialise 

async function init() {
  await loadVocab();
  const onnxOk = await loadONNXModel();
  modelMode    = onnxOk ? 'onnx' : 'lexicon';
  isInitialised = true;
  self.postMessage({
    type:   'READY',
    mode:   modelMode,
    reason: onnxOk ? null : 'ONNX model not available — using lexicon scorer',
  });
  console.log(`[SOMER Worker] Ready [mode=${modelMode}]`);
}

//  Message Handler 

self.onmessage = async (event) => {
  const { type, id, text, texts } = event.data;

  if (type === 'INIT') {
    if (!isInitialised) await init();
    else self.postMessage({ type: 'READY', mode: modelMode });
    return;
  }

  // Ensure initialised
  if (!isInitialised) await init();

  if (type === 'SCORE') {
    const result = await scoreText(text || '');
    self.postMessage({ type: 'SCORE_RESULT', id, ...result });
    return;
  }

  if (type === 'SCORE_BATCH') {
    const results = await Promise.all((texts || []).map(t => scoreText(t)));
    self.postMessage({ type: 'BATCH_RESULT', id, results });
    return;
  }
};

// Auto-initialise on load
init();
