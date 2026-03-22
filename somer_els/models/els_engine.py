"""
SOMER ELS Pipeline -- Emotion Load Scoring Engine
--------------------------------------------------
This module is the core intelligence of SOMER. It takes a piece of text
(a social media post caption, video title, or transcript) and returns an
Emotion Load Score (ELS) between 0 and 100.

Score levels:
  0-40   CALM     -> Normal content, no intervention needed
  41-65  ELEVATED -> Mildly concerning, soft nudge possible
  66-80  HIGH     -> Heavy content, balance injection recommended
  81-100 CRITICAL -> Crisis content, hard stop intervention

Scoring formula:
  base         = (1 - sentiment_polarity) / 2 * 100
  ELS          = base * 0.55
               + topic_severity * 100 * 0.35
               + intensifier_boost * 0.10
  ELS clamped to [0, 100]

Model loading priority:
  1. Fine-tuned DistilBERT regression model (models/somer_els_v1/)
     -> Direct ELS output, blended 70/30 with topic/intensifier signal
  2. SST-2 DistilBERT classification baseline
     -> Sentiment output fed into the ELS formula
  3. Lexicon scorer
     -> Dictionary-based sentiment, always available, no model needed
"""

from __future__ import annotations

import re
import time
import logging
import os
import threading
from functools import lru_cache
from typing import Optional

from models.schemas import ContentItem, ELSScore

logger = logging.getLogger("somer.els")


# ============================================================================
# TOPIC TAXONOMY
# ============================================================================
# Each entry defines a category of emotionally harmful content.
# The weight determines how much this category contributes to the ELS score.
#
# Context negation: entries with a "negator" key have their weight reduced
# to NEGATOR_REDUCTION fraction when the negator pattern also matches.
# This handles cases like "dead" in "I'm dead lol" (humour, not death).
# ============================================================================

TOPIC_TAXONOMY = [
    {
        "category": "violence_conflict",
        "weight":   0.90,  # Highest weight -- most emotionally harmful content
        "pattern":  re.compile(
            r"\b(war|attack|bombing|shooting|killed|massacre|genocide|"
            r"conflict|terror|explosion|militant|airstrike|casualties|"
            r"gunfire|hostilities|armed.conflict|siege|shelling)\b", re.I),
    },
    {
        "category": "death_disaster",
        "weight":   0.85,
        "pattern":  re.compile(
            r"\b(died|death|dead|disaster|earthquake|flood|hurricane|"
            r"tsunami|fatalities|collapsed|wildfire|victims|death.toll|"
            r"drowning|perished|buried.alive)\b", re.I),
        # Negator pattern: "dead" in humour/slang context should not score high.
        # Examples that should be negated:
        #   "we are so dead for being late hahaha"  -> slang, not death
        #   "I'm dead lol this meme is everything"  -> humour
        # Examples that should NOT be negated:
        #   "BREAKING: hundreds dead in flooding"   -> genuine disaster content
        #   "earthquake death toll rising"          -> genuine disaster content
        "negator":  re.compile(
            r"(?:"
            r"\b(?:inside|tired|serious|joke|meme|funny|literally|"
            r"honestly|omg|bruh|lol|lmao|lmfao|rofl|fr|ngl|imo|"
            r"bro|sis|bestie|mate|dude|assignment|homework|class|"
            r"school|exam|test|quiz|forgot|late|oops|whoops)\b"
            r"|hah[ha]+"     # matches haha, hahaha, hahahaha etc.
            r")", re.I),
    },
    {
        "category": "mental_health_crisis",
        "weight":   0.80,
        # Expanded to cover colloquial expressions of distress, not just
        # clinical terminology. Real users rarely say "I feel suicidal" --
        # they say "dead inside", "nothing matters", "I can't go on".
        "pattern":  re.compile(
            r"\b(suicide|suicidal|self.harm|self harm|depression|depressed|"
            r"hopeless|worthless|end.it.all|overdose|"
            r"dead inside|feeling dead|not okay|not good|"
            r"empty inside|feel empty|emotionally numb|numb inside|"
            r"cant go on|can't go on|no point|give up on life|"
            r"breaking down|falling apart|mentally exhausted|"
            r"emotionally drained|want to disappear|"
            r"no reason to live|lost the will|nothing matters anymore|"
            r"feel like a burden|don't want to be here)\b", re.I),
    },
    {
        "category": "hate_hostility",
        "weight":   0.75,
        "pattern":  re.compile(
            r"\b(hate|racist|racism|kill yourself|kys|threaten|"
            r"harassment|harassing|abuse|bullying|bully|slur|"
            r"death.threat|go.die|targeted|doxxing)\b", re.I),
    },
    {
        "category": "climate_doom",
        "weight":   0.65,
        "pattern":  re.compile(
            r"\b(climate.crisis|extinction|apocalypse|collapse|"
            r"uninhabitable|mass.extinction|doomed|climate.catastrophe|"
            r"planet.dying|end.of.the.world|existential.threat)\b", re.I),
    },
    {
        "category": "health_fear",
        "weight":   0.60,
        "pattern":  re.compile(
            r"\b(pandemic|outbreak|epidemic|cancer|terminal|"
            r"contagious|fatal|plague|deadly.virus|mass.infection|"
            r"spreading.fast|no.cure|untreatable)\b", re.I),
    },
    {
        "category": "economic_anxiety",
        "weight":   0.45,  # Lower weight -- financial stress is common but less acute
        "pattern":  re.compile(
            r"\b(recession|crash|bankrupt|unemployment|poverty|"
            r"debt.crisis|market.collapse|layoffs|cost.of.living|"
            r"can't afford|financial.ruin|losing.everything)\b", re.I),
    },
    {
        "category": "crime_violence",
        "weight":   0.70,
        "pattern":  re.compile(
            r"\b(murder|robbery|assault|stabbing|crime.wave|"
            r"kidnap|hostage|gang.violence|carjacking|home.invasion)\b", re.I),
    },
]

# When a negator pattern fires alongside the main topic pattern,
# reduce the topic weight to this fraction of its original value.
NEGATOR_REDUCTION = 0.2  # 80% reduction -- context makes it low-harm content


# ============================================================================
# INTENSIFIER LEXICON
# ============================================================================
# Words that amplify emotional load beyond what raw sentiment captures.
# Values are the boost added to the final ELS score (capped at 20 total).
# ============================================================================

INTENSIFIERS = {
    # Disaster and crisis amplifiers
    "devastating":   8.0,
    "horrifying":    8.5,
    "terrifying":    8.0,
    "catastrophic":  9.0,
    "unbearable":    7.5,
    "traumatic":     7.0,
    "shocking":      5.0,
    "outrageous":    5.5,
    "heartbreaking": 6.5,
    "brutal":        7.0,
    "horrific":      8.0,
    "nightmare":     6.0,
    "deadly":        7.5,
    "fatal":         7.5,
    "severe":        5.0,
    "terrible":      5.5,
    "appalling":     6.5,
    "harrowing":     7.5,
    # Emotional distress amplifiers
    "hopeless":      7.0,
    "worthless":     7.5,
    "miserable":     6.0,
    "exhausted":     4.0,
    "overwhelmed":   5.0,
    "destroyed":     6.0,
    "shattered":     6.5,
    "broken":        5.5,
    "suffocating":   6.0,
    "drowning":      5.5,
}

# Structural amplifiers: patterns that boost score based on text formatting
# rather than specific words. Each tuple is (compiled_pattern, boost_value).
STRUCTURAL_AMPLIFIERS = [
    (re.compile(r"[A-Z]{4,}"),                    3.0),  # ALL CAPS words suggest urgency
    (re.compile(r"!{2,}"),                        2.5),  # Multiple exclamation marks
    (re.compile(r"\?{2,}"),                       1.5),  # Multiple question marks
    (re.compile(r"\b(breaking|urgent)\b", re.I), 2.0),  # News urgency keywords
]


# ============================================================================
# LEXICON SCORER (fallback when no transformer model is available)
# ============================================================================

class LexiconScorer:
    """
    Dictionary-based sentiment scorer.

    This is the fallback scorer used when the transformer model is unavailable.
    It maps individual words to sentiment scores and returns the average.

    Limitations:
    - Context-blind: "dead" is always negative regardless of context
    - No understanding of negation: "not great" scores positively
    - Limited vocabulary: only covers the most common sentiment words

    These limitations are acceptable for the fallback path because:
    - The topic taxonomy and intensifier boost still apply
    - It provides a reasonable approximation for obvious cases
    - It is instantaneous (no inference time)
    """

    # Words with positive sentiment polarity and their scores (0 to 1)
    POSITIVE = {
        "happy": 0.7, "joy": 0.8, "love": 0.8, "great": 0.6, "amazing": 0.8,
        "wonderful": 0.8, "hope": 0.6, "beautiful": 0.7, "peace": 0.7,
        "excited": 0.6, "grateful": 0.7, "blessed": 0.6, "calm": 0.5,
    }

    # Words with negative sentiment polarity and their scores (0 to 1)
    # These are subtracted from the sentiment average (converted to negative)
    NEGATIVE = {
        "sad": 0.6, "angry": 0.7, "hate": 0.8, "fear": 0.7, "terrible": 0.8,
        "awful": 0.8, "bad": 0.5, "danger": 0.7, "attack": 0.8, "dead": 0.9,
        "hopeless": 0.9, "worthless": 0.9, "empty": 0.6, "numb": 0.6,
        "broken": 0.7, "exhausted": 0.5, "overwhelmed": 0.6,
    }

    def predict_sentiment(self, text: str) -> float:
        """
        Compute sentiment polarity from word-level scores.

        Returns:
            float: sentiment in [-1.0, +1.0]
                   +1.0 = very positive
                   -1.0 = very negative
                    0.0 = neutral (default when no words match)
        """
        tokens = re.findall(r"\b\w+\b", text.lower())
        scores = []
        for token in tokens:
            if token in self.POSITIVE:
                scores.append(self.POSITIVE[token])
            elif token in self.NEGATIVE:
                scores.append(-self.NEGATIVE[token])  # negative words subtract
        return sum(scores) / len(scores) if scores else 0.0


# ============================================================================
# TRANSFORMER SCORER
# ============================================================================

class TransformerScorer:
    """
    Wraps the DistilBERT model for ELS inference.

    Supports two operating modes:
      - regression:      Fine-tuned model that directly outputs ELS score [0-1]
      - classification:  SST-2 base model that outputs sentiment polarity

    The regression mode is preferred because it was trained specifically on
    social media ELS data. The classification mode (SST-2) is a fallback
    for when the fine-tuned model is not available.

    Model loading is lazy and runs in a background thread to avoid
    blocking the FastAPI startup.
    """

    def __init__(self, model_path: str):
        self.model_path  = model_path
        self.pipeline    = None   # used in classification mode
        self.mode        = None   # 'regression' or 'classification'
        self._lock       = threading.Lock()
        self._loaded     = False

    def load(self) -> bool:
        """
        Load the model from disk or HuggingFace Hub.

        Returns:
            bool: True if any model (regression or classification) loaded successfully.
        """
        with self._lock:
            # Prevent double-loading in concurrent environments
            if self._loaded:
                return self.pipeline is not None or self.mode == "regression"

            try:
                import torch
                from transformers import (
                    DistilBertTokenizerFast,
                    DistilBertForSequenceClassification,
                    pipeline,
                )

                # Check if our fine-tuned model exists locally
                if os.path.exists(os.path.join(self.model_path, "config.json")):
                    logger.info(f"Loading fine-tuned model from {self.model_path}...")
                    self._tokenizer = DistilBertTokenizerFast.from_pretrained(self.model_path)
                    self._model     = DistilBertForSequenceClassification.from_pretrained(
                        self.model_path, num_labels=1
                    )
                    # Use GPU if available (CUDA or Apple Silicon MPS), otherwise CPU
                    self._device = "cuda" if torch.cuda.is_available() else "cpu"
                    self._model.to(self._device).eval()  # eval() disables dropout
                    self.mode = "regression"
                    logger.info("Fine-tuned regression model loaded.")

                else:
                    # Fall back to SST-2 base model from HuggingFace Hub
                    logger.info("Fine-tuned model not found. Loading SST-2 baseline...")
                    self.pipeline = pipeline(
                        "sentiment-analysis",
                        model="distilbert-base-uncased-finetuned-sst-2-english",
                        truncation=True,
                        max_length=128,
                    )
                    self.mode = "classification"
                    logger.info("SST-2 classification model loaded.")

                self._loaded = True
                return True

            except Exception as e:
                # If both model paths fail, fall back to lexicon scorer
                logger.warning(f"Transformer load failed: {e}. Using lexicon fallback.")
                self._loaded = True
                return False

    def predict_els_direct(self, text: str) -> Optional[float]:
        """
        Run regression inference to get ELS score directly.

        Only available when mode == 'regression'.

        Returns:
            float: ELS score in [0, 100], or None if inference fails.
        """
        if self.mode != "regression":
            return None
        try:
            import torch
            # Tokenise -- max 128 tokens is sufficient for social media posts
            enc = self._tokenizer(
                text,
                max_length=128,
                padding="max_length",
                truncation=True,
                return_tensors="pt",
            )
            with torch.no_grad():  # disable gradient computation for inference
                logits = self._model(
                    input_ids=enc["input_ids"].to(self._device),
                    attention_mask=enc["attention_mask"].to(self._device),
                ).logits
            # The model outputs a raw logit. Apply sigmoid to get [0,1] then scale to [0,100].
            els = float(torch.sigmoid(logits).squeeze().item()) * 100
            return round(min(100.0, max(0.0, els)), 2)

        except Exception as e:
            logger.warning(f"Regression inference failed: {e}")
            return None

    def batch_predict_els(self, texts: list[str]) -> list[Optional[float]]:
        """
        Batch regression inference for multiple texts.

        More efficient than calling predict_els_direct in a loop because
        the tokeniser and model handle the full batch in one forward pass.

        Returns:
            list: ELS scores for each input text. None if inference failed.
        """
        if self.mode != "regression":
            return [None] * len(texts)
        try:
            import torch
            # Batch tokenisation with dynamic padding to longest sequence in batch
            enc = self._tokenizer(
                texts,
                max_length=128,
                padding=True,    # pad to longest in batch, not fixed max_length
                truncation=True,
                return_tensors="pt",
            )
            with torch.no_grad():
                logits = self._model(
                    input_ids=enc["input_ids"].to(self._device),
                    attention_mask=enc["attention_mask"].to(self._device),
                ).logits
            scores = (torch.sigmoid(logits).squeeze(-1) * 100).cpu().tolist()
            # Handle edge case: single item returns a scalar, not a list
            if isinstance(scores, float):
                scores = [scores]
            return [round(min(100.0, max(0.0, s)), 2) for s in scores]

        except Exception as e:
            logger.warning(f"Batch inference failed: {e}")
            return [None] * len(texts)

    def predict_sentiment(self, text: str) -> float:
        """
        Predict sentiment polarity for use in the ELS formula.

        In regression mode: converts the direct ELS output back to a
        sentiment-like polarity for schema consistency.

        In classification mode: uses the SST-2 POSITIVE/NEGATIVE output
        as the sentiment signal.

        Returns:
            float: polarity in [-1.0, +1.0]
        """
        if self.mode == "regression":
            # Convert ELS back to polarity: ELS 100 = -1.0, ELS 0 = +1.0
            els = self.predict_els_direct(text)
            return round(1.0 - (els / 50.0), 4) if els is not None else 0.0

        if self.mode == "classification" and self.pipeline:
            try:
                result = self.pipeline(text[:512])[0]  # limit to 512 chars for speed
                score  = result["score"]
                return score if result["label"] == "POSITIVE" else -score
            except Exception:
                return 0.0

        return 0.0  # both paths failed -- return neutral


# ============================================================================
# ELS ENGINE (main public class)
# ============================================================================

class ELSEngine:
    """
    Main ELS scoring engine. Thread-safe singleton.

    Coordinates the three scoring components:
      1. Transformer (regression or classification)
      2. Topic taxonomy (pattern matching + negation)
      3. Intensifier boost (word + structural amplifiers)

    In regression mode, the formula is:
      raw = transformer_direct * 0.70 + topic_sev * 100 * 0.30 + boost * 0.10

    In classification/lexicon mode:
      base = (1 - sentiment) / 2 * 100
      raw  = base * 0.55 + topic_sev * 100 * 0.35 + boost * 0.10

    The regression blend (70/30) gives more weight to the model's direct
    ELS judgment while still incorporating topic severity as a safety net
    for content the model might underestimate.
    """

    def __init__(self, model_path: str = "models/somer_els_v1", use_transformer: bool = True):
        self.use_transformer  = use_transformer
        self._transformer     = TransformerScorer(model_path) if use_transformer else None
        self._lexicon         = LexiconScorer()
        self._transformer_ok  = False

        if use_transformer:
            # Load model in background thread so the server starts immediately
            threading.Thread(target=self._warmup, daemon=True).start()

        logger.info(f"ELSEngine initialised [transformer={'on' if use_transformer else 'off'}]")

    def _warmup(self):
        """Background thread: load the transformer model and report result."""
        self._transformer_ok = self._transformer.load()
        logger.info(f"ELSEngine warm-up complete [mode={self.get_mode()}]")

    def score(self, item: ContentItem) -> ELSScore:
        """
        Score a ContentItem and return a fully populated ELSScore.

        Args:
            item: ContentItem with text, transcript, and/or ocr_text fields.

        Returns:
            ELSScore with raw_score, level, component breakdowns, and latency.
        """
        t0   = time.perf_counter()
        text = item.combined_text()  # merges text + transcript + ocr_text

        # Return neutral score for empty or very short text
        if not text:
            return ELSScore.from_components(
                content_id=item.content_id,
                sentiment=0.0,
                topic_severity=0.0,
                intensifier_boost=0.0,
                dominant_emotions=["neutral"],
            )

        # Compute topic severity and intensifier boost (always applied regardless of model mode)
        topic_sev, emotions = self._topic_severity(text)
        boost               = self._intensifier_boost(text)

        # Regression mode: use transformer's direct ELS output as primary signal
        if (self.use_transformer
                and self._transformer_ok
                and self._transformer.mode == "regression"):
            els_direct = self._transformer.predict_els_direct(text)
            if els_direct is not None:
                # Blend model output with topic/intensifier for robustness
                raw = els_direct * 0.70 + topic_sev * 100 * 0.30 + boost * 0.10
                raw = max(0.0, min(100.0, raw))
                return ELSScore.from_components(
                    content_id=item.content_id,
                    sentiment=round(1.0 - (els_direct / 50.0), 4),
                    topic_severity=topic_sev,
                    intensifier_boost=boost,
                    dominant_emotions=emotions,
                    latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                    raw_override=round(raw, 2),
                )

        # Classification or lexicon mode: use formula-based scoring
        sentiment = (
            self._transformer.predict_sentiment(text)
            if self.use_transformer and self._transformer_ok
            else self._lexicon.predict_sentiment(text)
        )
        return ELSScore.from_components(
            content_id=item.content_id,
            sentiment=sentiment,
            topic_severity=topic_sev,
            intensifier_boost=boost,
            dominant_emotions=emotions,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        )

    def score_batch(self, items: list[ContentItem]) -> list[ELSScore]:
        """
        Score a list of ContentItems using batched inference when available.

        Batching is more efficient than scoring items individually because
        the tokeniser and model process the whole batch in one forward pass.
        """
        if (self.use_transformer
                and self._transformer_ok
                and self._transformer.mode == "regression"):
            texts    = [item.combined_text() for item in items]
            els_list = self._transformer.batch_predict_els(texts)
            results  = []
            for item, els_direct in zip(items, els_list):
                if els_direct is not None:
                    text = item.combined_text()
                    ts, ems = self._topic_severity(text)
                    b   = self._intensifier_boost(text)
                    raw = max(0.0, min(100.0, els_direct * 0.70 + ts * 100 * 0.30 + b * 0.10))
                    results.append(ELSScore.from_components(
                        content_id=item.content_id,
                        sentiment=round(1.0 - (els_direct / 50.0), 4),
                        topic_severity=ts, intensifier_boost=b,
                        dominant_emotions=ems, latency_ms=0.0,
                        raw_override=round(raw, 2),
                    ))
                else:
                    results.append(self.score(item))
            return results

        # No batch optimisation available -- fall back to individual scoring
        return [self.score(item) for item in items]

    def _topic_severity(self, text: str) -> tuple[float, list[str]]:
        """
        Compute topic severity from pattern matching with negation support.

        Multiple categories can match. The final severity is:
          highest_weight + 0.2 * second_highest_weight (capped at 1.0)

        This prevents double-counting while still boosting content that
        touches multiple harmful categories (e.g. violent disaster).

        Returns:
            (severity: float [0-1], matched_categories: list[str])
        """
        matched = []
        for topic in TOPIC_TAXONOMY:
            if topic["pattern"].search(text):
                weight = topic["weight"]
                # Apply negation: context suggests benign use of a trigger word
                if "negator" in topic and topic["negator"].search(text):
                    weight = round(weight * NEGATOR_REDUCTION, 4)
                    logger.debug(
                        f"[Topic] '{topic['category']}' negated | "
                        f"reduced to {weight} | text: '{text[:50]}'"
                    )
                matched.append((topic["category"], weight))

        if not matched:
            return 0.0, ["general"]

        # Sort by severity descending to find the dominant emotion
        matched.sort(key=lambda x: x[1], reverse=True)
        severity = matched[0][1]
        # Secondary category contributes 20% of its weight
        if len(matched) > 1:
            severity = min(1.0, severity + matched[1][1] * 0.2)

        return round(severity, 4), [m[0] for m in matched[:3]]

    def _intensifier_boost(self, text: str) -> float:
        """
        Compute the intensifier boost from amplifying words and text structure.

        Capped at 20 to prevent any single post from dominating purely
        through use of all-caps or excessive exclamation marks.

        Returns:
            float: boost value in [0, 20]
        """
        # Lexical intensifiers: specific amplifying words
        boost = sum(
            w for word, w in INTENSIFIERS.items()
            if re.search(rf"\b{word}\b", text, re.I)
        )
        # Structural amplifiers: formatting patterns
        for pattern, w in STRUCTURAL_AMPLIFIERS:
            matches = pattern.findall(text)
            # Cap at 3 occurrences per pattern to prevent gaming
            boost += min(len(matches), 3) * w

        return round(min(boost, 20.0), 2)

    def get_mode(self) -> str:
        """Return a human-readable description of the current scoring mode."""
        if not self.use_transformer:
            return "lexicon"
        if not self._transformer_ok:
            return "lexicon (transformer failed)"
        return f"transformer:{self._transformer.mode}"


# ============================================================================
# SINGLETON
# ============================================================================

@lru_cache(maxsize=1)
def get_els_engine(use_transformer: bool = True) -> ELSEngine:
    """
    Return the singleton ELSEngine instance.

    The lru_cache ensures only one instance exists per process.
    The model_path can be overridden via the SOMER_MODEL_PATH environment variable.
    """
    return ELSEngine(
        model_path=os.getenv("SOMER_MODEL_PATH", "models/somer_els_v1"),
        use_transformer=use_transformer,
    )
