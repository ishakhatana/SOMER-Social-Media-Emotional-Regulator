/**
 * SOMER -- ELS Engine (Browser, Server-First)
 * ============================================
 *
 * This file handles all emotional load scoring in the browser.
 * It is loaded as a content script on both YouTube and Instagram.
 *
 * Scoring priority (tried in order, falls back on failure):
 *   1. FastAPI server (localhost:8000)
 *      Uses the fine-tuned DistilBERT regression model.
 *      Best accuracy. Requires the Python server to be running.
 *
 *   2. ONNX Web Worker (content/workers/els-worker.js)
 *      Uses the quantised ONNX model in a background thread.
 *      Requires running training/export_onnx.py first.
 *
 *   3. JavaScript Lexicon (built into this file)
 *      Pure JavaScript dictionary-based scoring.
 *      Always works, even with no server or ONNX model.
 *      Less accurate on edge cases (slang, sarcasm).
 *
 * Public API (used by instagram.js and youtube.js):
 *   SOMER_ELS.score(text, contentId)   -> Promise<ELSScore>
 *   SOMER_ELS.scoreBatch(texts)        -> Promise<ELSScore[]>
 *   SOMER_ELS.getMode()                -> 'server' | 'onnx' | 'lexicon'
 */

const SOMER_ELS = (() => {
  'use strict';

  // =========================================================================
  // CONFIGURATION
  // =========================================================================

  // URL of the local FastAPI server.
  // The extension will attempt to connect to this on startup and every 30s.
  const SERVER_URL = 'http://localhost:8000';

  // Maximum time in milliseconds to wait for a server response.
  // If the server takes longer than this, fall back to lexicon scoring.
  // Kept short (300ms) to avoid blocking the feed scroll experience.
  const SERVER_TIMEOUT_MS = 300;

  // Session ID sent with all server requests.
  // This is not a user identifier -- it is used only to track spiral state
  // across multiple posts in the same scroll session on the server side.
  const SESSION_ID = 'browser_extension';

  // =========================================================================
  // STATE
  // =========================================================================

  let scoringMode     = 'lexicon'; // current active scoring mode
  let serverAvailable = false;     // whether localhost:8000 responded to health check
  let worker          = null;      // ONNX Web Worker instance (may be null)
  let workerReady     = false;     // whether the worker has completed initialisation
  let pendingCalls    = new Map(); // Map<callId, {resolve, reject}> for worker promises
  let callCounter     = 0;         // incremented per call for unique IDs


  // =========================================================================
  // ELS LEVEL DEFINITIONS
  // =========================================================================

  const ELS_LEVELS = {
    CALM:     { min: 0,  max: 40  },
    ELEVATED: { min: 41, max: 65  },
    HIGH:     { min: 66, max: 80  },
    CRITICAL: { min: 81, max: 100 },
  };


  // =========================================================================
  // LEXICON SCORER (Fallback -- pure JavaScript, no network calls)
  // =========================================================================
  //
  // This replicates the Python LexiconScorer and topic taxonomy in JavaScript.
  // It is less accurate than the transformer model but always available.
  // Key limitation: context-blind ("dead" is always negative, "dead lol" is not handled)
  // The negator system partially addresses this.
  // =========================================================================

  // Topic categories and their severity weights.
  // Entries with a "negator" field apply context reduction.
  const TOPIC_TAXONOMY = [
    {
      category: 'violence_conflict',
      weight:   0.90,
      pattern:  /\b(war|attack|bombing|shooting|killed|massacre|genocide|conflict|terror|explosion|militant|casualties)\b/gi,
    },
    {
      category: 'death_disaster',
      weight:   0.85,
      pattern:  /\b(died|death|dead|disaster|earthquake|flood|hurricane|tsunami|fatalities|wildfire|victims)\b/gi,
      // Negator: if these signals appear with "dead", it is likely slang/humour
      negator:  /\b(?:inside|tired|serious|joke|meme|funny|literally|honestly|omg|bruh|lol|lmao|lmfao|rofl|fr|ngl|bro|sis|assignment|homework|class|school|exam|forgot|late|oops)\b|hah[ha]+/gi,
    },
    {
      category: 'mental_health_crisis',
      weight:   0.80,
      // Expanded to cover colloquial expressions of distress
      pattern:  /\b(suicide|self.harm|depression|depressed|hopeless|worthless|overdose|dead inside|feeling dead|not okay|empty inside|cant go on|falling apart|emotionally drained|nothing matters)\b/gi,
    },
    {
      category: 'hate_hostility',
      weight:   0.75,
      pattern:  /\b(hate|racist|kill yourself|kys|threaten|harassment|abuse|bullying)\b/gi,
    },
    {
      category: 'climate_doom',
      weight:   0.65,
      pattern:  /\b(climate.crisis|extinction|apocalypse|collapse|uninhabitable|doomed)\b/gi,
    },
    {
      category: 'health_fear',
      weight:   0.60,
      pattern:  /\b(pandemic|outbreak|epidemic|cancer|terminal|contagious|fatal|plague)\b/gi,
    },
    {
      category: 'economic_anxiety',
      weight:   0.45,
      pattern:  /\b(recession|crash|bankrupt|unemployment|poverty|debt.crisis|layoffs)\b/gi,
    },
    {
      category: 'crime_violence',
      weight:   0.70,
      pattern:  /\b(murder|robbery|assault|stabbing|kidnap|hostage)\b/gi,
    },
  ];

  // Weight reduction factor when the negator pattern fires.
  // 0.2 = the word still has 20% of its original weight (it may still be mildly concerning).
  const NEGATOR_REDUCTION = 0.2;

  // Amplifying words that boost the ELS score beyond sentiment polarity.
  const INTENSIFIERS = {
    devastating: 8, horrifying: 8.5, terrifying: 8, catastrophic: 9,
    unbearable: 7.5, traumatic: 7, shocking: 5, heartbreaking: 6.5,
    brutal: 7, horrific: 8, deadly: 7.5, hopeless: 7, worthless: 7.5,
    miserable: 6, shattered: 6.5, broken: 5.5, overwhelming: 5,
  };

  // Basic positive and negative word sentiment scores.
  const POSITIVE_WORDS = {
    happy: 0.7, joy: 0.8, love: 0.8, great: 0.6, amazing: 0.8,
    wonderful: 0.8, beautiful: 0.7, hope: 0.6, peaceful: 0.7, grateful: 0.7,
  };
  const NEGATIVE_WORDS = {
    sad: 0.6, angry: 0.7, hate: 0.8, fear: 0.7, terrible: 0.8,
    awful: 0.8, bad: 0.5, dead: 0.9, hopeless: 0.9, empty: 0.6,
  };

  /**
   * Score text using the JavaScript lexicon (no server or model required).
   *
   * @param {string} text - The text to score.
   * @returns {object} - { rawScore, level, dominantEmotions, sentimentScore, topicSeverity, intensifierBoost }
   */
  function lexiconScore(text) {
    const lower  = text.toLowerCase();
    const tokens = lower.match(/\b\w+\b/g) || [];

    // 1. Compute sentiment from word-level scores
    const sentimentScores = tokens
      .map(t => {
        if (POSITIVE_WORDS[t] !== undefined) return POSITIVE_WORDS[t];
        if (NEGATIVE_WORDS[t] !== undefined) return -NEGATIVE_WORDS[t];
        return null;
      })
      .filter(s => s !== null);
    const sentiment = sentimentScores.length
      ? sentimentScores.reduce((a, b) => a + b, 0) / sentimentScores.length
      : 0;

    // 2. Compute topic severity with negation
    const matched = [];
    for (const topic of TOPIC_TAXONOMY) {
      topic.pattern.lastIndex = 0; // reset global regex state before each test
      if (topic.pattern.test(lower)) {
        let weight = topic.weight;
        if (topic.negator) {
          topic.negator.lastIndex = 0;
          if (topic.negator.test(text)) {
            // Context suggests this is slang/humour -- reduce weight significantly
            weight = Math.round(weight * NEGATOR_REDUCTION * 10000) / 10000;
          }
        }
        matched.push({ category: topic.category, weight });
      }
    }
    matched.sort((a, b) => b.weight - a.weight);
    let topicSeverity = matched.length ? matched[0].weight : 0;
    // Secondary category adds 20% of its weight
    if (matched.length > 1) {
      topicSeverity = Math.min(1.0, topicSeverity + matched[1].weight * 0.2);
    }

    // 3. Compute intensifier boost from amplifying words and structural patterns
    let boost = 0;
    for (const [word, w] of Object.entries(INTENSIFIERS)) {
      if (new RegExp(`\\b${word}\\b`, 'i').test(lower)) boost += w;
    }
    // ALL CAPS words suggest urgency
    boost += Math.min((text.match(/[A-Z]{4,}/g) || []).length, 3) * 3.0;
    // Multiple exclamation marks
    boost += Math.min((text.match(/!{2,}/g) || []).length, 3) * 2.5;
    boost = Math.min(boost, 20); // cap boost at 20

    // 4. Combine using the ELS formula
    const base = (1 - sentiment) / 2 * 100;
    const raw  = Math.max(0, Math.min(100,
      base * 0.55 + topicSeverity * 100 * 0.35 + boost * 0.10
    ));

    return {
      rawScore:        Math.round(raw * 100) / 100,
      level:           scoreToLevel(raw),
      dominantEmotions: matched.slice(0, 3).map(m => m.category) || ['general'],
      sentimentScore:  Math.round(sentiment * 10000) / 10000,
      topicSeverity:   Math.round(topicSeverity * 10000) / 10000,
      intensifierBoost: Math.round(boost * 100) / 100,
    };
  }

  /**
   * Convert a raw ELS score to a level label.
   *
   * @param {number} score - ELS score in [0, 100]
   * @returns {string} - 'CALM', 'ELEVATED', 'HIGH', or 'CRITICAL'
   */
  function scoreToLevel(score) {
    if (score <= 40) return 'CALM';
    if (score <= 65) return 'ELEVATED';
    if (score <= 80) return 'HIGH';
    return 'CRITICAL';
  }


  // =========================================================================
  // SERVER SCORING (Priority 1 -- best accuracy)
  // =========================================================================

  /**
   * Score text by calling the FastAPI server.
   *
   * The server uses the fine-tuned DistilBERT regression model which is
   * significantly more accurate than the lexicon on edge cases.
   *
   * @param {string} text      - Text to score
   * @param {string} contentId - Unique identifier for this content item
   * @returns {Promise<object>} - ELS score object
   * @throws {Error}           - If server is unreachable or times out
   */
  async function serverScore(text, contentId) {
    // AbortController allows us to cancel the fetch after SERVER_TIMEOUT_MS
    const controller = new AbortController();
    const timeout    = setTimeout(() => controller.abort(), SERVER_TIMEOUT_MS);
    try {
      const response = await fetch(`${SERVER_URL}/score`, {
        method:  'POST',
        headers: { 'Content-Type': 'application/json' },
        signal:  controller.signal,
        body: JSON.stringify({
          item: {
            content_id:     contentId,
            session_id:     SESSION_ID,
            text,
            user_age_group: 'teen',
            platform:       'youtube',
          }
        }),
      });
      clearTimeout(timeout);
      if (!response.ok) throw new Error(`Server returned ${response.status}`);
      const data = await response.json();
      const els  = data.els;
      return {
        rawScore:         els.raw_score,
        level:            els.level.replace('ELSLevel.', ''),
        dominantEmotions: els.dominant_emotions || ['general'],
        sentimentScore:   els.sentiment_score,
        topicSeverity:    els.topic_severity,
        intensifierBoost: els.intensifier_boost,
        latencyMs:        els.latency_ms,
        mode:             'server',
      };
    } catch (e) {
      clearTimeout(timeout);
      throw e; // caller handles the fallback
    }
  }

  /**
   * Check if the FastAPI server is available and get its ELS mode.
   * Called on startup and every 30 seconds.
   */
  async function checkServerAvailable() {
    try {
      const response = await fetch(`${SERVER_URL}/health`, {
        signal: AbortSignal.timeout(1000),
      });
      if (response.ok) {
        const data = await response.json();
        serverAvailable = true;
        scoringMode     = 'server';
        console.log(`[SOMER ELS] Server connected [els_mode=${data.pipeline?.els_mode}]`);
        return true;
      }
    } catch (e) {
      serverAvailable = false;
      console.log('[SOMER ELS] Server not reachable -- using lexicon fallback');
    }
    return false;
  }


  // =========================================================================
  // ONNX WEB WORKER (Priority 2 -- browser-side model)
  // =========================================================================

  /**
   * Initialise the ONNX Web Worker.
   *
   * The worker runs the quantised DistilBERT model in a background thread,
   * so ELS inference never blocks the main browser thread or feed rendering.
   *
   * The worker file location must be declared in manifest.json under
   * web_accessible_resources for Chrome to allow loading it.
   */
  function initWorker() {
    try {
      const workerUrl = chrome.runtime.getURL('content/workers/els-worker.js');
      worker          = new Worker(workerUrl);

      // Handle messages from the worker
      worker.onmessage = (event) => {
        const { type, id, els, level, latencyMs, mode, results, reason } = event.data;

        if (type === 'READY') {
          // Worker has finished loading (or failed to load ONNX model)
          workerReady = true;
          if (!serverAvailable) {
            scoringMode = mode;
            console.log(`[SOMER ELS] Worker ready [mode=${mode}]${reason ? ' -- ' + reason : ''}`);
          }
          return;
        }

        // Resolve the pending promise for this call ID
        const pending = pendingCalls.get(id);
        if (!pending) return;
        pendingCalls.delete(id);

        if (type === 'SCORE_RESULT') {
          pending.resolve({ rawScore: els, level, latencyMs, mode });
        }
        if (type === 'BATCH_RESULT') {
          pending.resolve(results);
        }
      };

      worker.onerror = (e) => {
        console.warn('[SOMER ELS] Worker not available');
        worker      = null;
        workerReady = false;
      };

      // Trigger worker initialisation (loads vocab and ONNX model)
      worker.postMessage({ type: 'INIT' });

    } catch (e) {
      console.log('[SOMER ELS] Worker not available');
      worker = null;
    }
  }

  /**
   * Score text using the ONNX Web Worker.
   * Returns null if the worker is not ready or times out.
   *
   * @param {string} text - Text to score
   * @returns {Promise<object|null>}
   */
  async function workerScore(text) {
    if (!worker || !workerReady) return null;
    const id = ++callCounter;
    return new Promise((resolve, reject) => {
      pendingCalls.set(id, { resolve, reject });
      worker.postMessage({ type: 'SCORE', id, text });
      // Timeout: if worker does not respond in 400ms, fall through to lexicon
      setTimeout(() => {
        if (pendingCalls.has(id)) {
          pendingCalls.delete(id);
          reject(new Error('Worker timeout'));
        }
      }, 400);
    });
  }


  // =========================================================================
  // PUBLIC API
  // =========================================================================

  /**
   * Score a single piece of text content.
   *
   * Tries server -> worker -> lexicon in order, falling back on any error.
   * Returns immediately with a CALM/neutral score for empty text.
   *
   * @param {string} text      - Text to score (caption, title, etc.)
   * @param {string} contentId - Unique ID for this content item (for logging)
   * @returns {Promise<ELSScore>}
   */
  async function score(text, contentId) {
    contentId = contentId || 'unknown';
    const t0  = performance.now();

    // Return neutral score immediately for empty or trivially short text
    if (!text || text.trim().length < 5) {
      return {
        contentId,
        rawScore:         0,
        level:            'CALM',
        dominantEmotions: ['neutral'],
        latencyMs:        0,
        mode:             scoringMode,
      };
    }

    // --- Priority 1: Server ---
    if (serverAvailable) {
      try {
        const result = await serverScore(text, contentId);
        return { contentId, ...result };
      } catch (e) {
        // Server timed out or returned an error -- fall through to worker
        console.debug('[SOMER ELS] Server miss, falling back:', e.message);
      }
    }

    // --- Priority 2: ONNX Worker ---
    if (workerReady) {
      try {
        const result = await workerScore(text);
        if (result) {
          return {
            contentId,
            rawScore:         result.rawScore,
            level:            result.level,
            dominantEmotions: ['model'],
            latencyMs:        result.latencyMs,
            mode:             'onnx',
          };
        }
      } catch (e) {
        // Worker timed out or failed -- fall through to lexicon
      }
    }

    // --- Priority 3: Lexicon (always succeeds) ---
    const result = lexiconScore(text);
    return {
      contentId,
      rawScore:         result.rawScore,
      level:            result.level,
      dominantEmotions: result.dominantEmotions,
      sentimentScore:   result.sentimentScore,
      topicSeverity:    result.topicSeverity,
      intensifierBoost: result.intensifierBoost,
      latencyMs:        Math.round((performance.now() - t0) * 100) / 100,
      mode:             'lexicon',
    };
  }

  /**
   * Score multiple texts. Uses Promise.all for concurrent server calls.
   *
   * @param {string[]} texts - Array of texts to score
   * @returns {Promise<ELSScore[]>}
   */
  async function scoreBatch(texts) {
    return Promise.all(texts.map((text, i) => score(text, `batch_${i}`)));
  }

  /** @returns {string} Current scoring mode: 'server', 'onnx', or 'lexicon' */
  function getMode() { return scoringMode; }


  // =========================================================================
  // INITIALISATION
  // =========================================================================

  // Check server availability on load, then start the worker as backup
  checkServerAvailable().then(() => {
    initWorker();
  });

  // Re-check server every 30 seconds to handle server restarts mid-session
  setInterval(checkServerAvailable, 30000);

  // Expose public API to content scripts (instagram.js, youtube.js)
  return { score, scoreBatch, getMode, scoreToLevel, ELS_LEVELS };

})();

// Make the module available as a global variable in the content script context
window.SOMER_ELS = SOMER_ELS;
