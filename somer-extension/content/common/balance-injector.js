/**
 * SOMER -- Balance Injector (Browser)
 * =====================================
 *
 * This module is responsible for selecting and injecting balance content
 * into the Instagram and YouTube DOM when a spiral is detected.
 *
 * Content types:
 *   factual_card     - Perspective-providing context cards
 *   uplifting        - Positive human/nature stories
 *   breathing        - Guided breathing exercises
 *   video_suggestion - Clickable YouTube video cards (cats, meditation, nature)
 *
 * Injection types (matching InterventionType in the Python pipeline):
 *   SOFT_NUDGE     - Small banner above the next feed item (auto-dismisses after 8s)
 *   BALANCE_INJECT - 1-2 full cards inserted before next feed item
 *   HARD_STOP      - Fullscreen breathing overlay + cards
 *
 * Session deduplication:
 *   A Set tracks content IDs shown in the current session.
 *   The same card is never shown twice until all cards have been shown,
 *   at which point the dedup set resets.
 *
 * Privacy:
 *   No content leaves the device. Feedback votes are stored in
 *   chrome.storage.local only.
 */

const SOMER_INJECTOR = (() => {

  // Content library loaded from balance-content.json at first injection
  let CONTENT_LIBRARY = [];

  // Tracks which content IDs have been shown in the current session
  let seenContentIds = new Set();

  // Whether the library has been loaded from the JSON file
  let isLoaded = false;


  // =========================================================================
  // CONTENT LIBRARY LOADING
  // =========================================================================

  /**
   * Load the balance content library from balance-content.json.
   * Called lazily on first injection attempt.
   * The file must be listed in manifest.json web_accessible_resources.
   */
  async function loadLibrary() {
    if (isLoaded) return;
    try {
      const url  = chrome.runtime.getURL('data/balance-content.json');
      const res  = await fetch(url);
      const data = await res.json();
      CONTENT_LIBRARY = data.items;
      isLoaded = true;
      console.log(`[SOMER Injector] Loaded ${CONTENT_LIBRARY.length} content items`);
    } catch (e) {
      console.error('[SOMER Injector] Failed to load content library:', e);
    }
  }


  // =========================================================================
  // CONTENT SELECTION
  // =========================================================================

  /**
   * Select balance content appropriate for the current context.
   *
   * Selection criteria:
   *   - Not already shown this session (deduplication)
   *   - Correct language
   *   - ELS score <= 35 (must not itself be stressful)
   *   - Matching age group (with teen as universal fallback)
   *
   * If all content has been shown (dedup exhausted), the seen set is cleared
   * and selection restarts. This avoids infinite recursion.
   *
   * @param {string} intervention - 'SOFT_NUDGE', 'BALANCE_INJECT', or 'HARD_STOP'
   * @param {string} ageGroup     - 'child', 'teen', or 'adult'
   * @param {string} language     - ISO 639-1 language code (e.g. 'en')
   * @returns {Array} - Selected content items
   */
  function selectContent(intervention, ageGroup, language) {
    ageGroup = ageGroup || 'teen';
    language = language || 'en';

    // Build eligible pool: correct language, low ELS, age match
    let pool = CONTENT_LIBRARY.filter(function(item) {
      return !seenContentIds.has(item.id)
        && item.language === language
        && item.elsScore <= 35
        && (item.ageGroup === ageGroup || item.ageGroup === 'teen');
    });

    // Relax age constraint if the age-filtered pool is empty
    if (pool.length === 0) {
      pool = CONTENT_LIBRARY.filter(function(item) {
        return !seenContentIds.has(item.id) && item.elsScore <= 35;
      });
    }

    // All content has been shown -- reset dedup and rebuild pool without recursion
    if (pool.length === 0) {
      seenContentIds.clear();
      pool = CONTENT_LIBRARY.filter(function(item) {
        return item.elsScore <= 35;
      });
    }

    // Absolute fallback -- return first item to prevent empty injection
    if (pool.length === 0) {
      return CONTENT_LIBRARY.length > 0 ? [CONTENT_LIBRARY[0]] : [];
    }

    return pickByStrategy(pool, intervention);
  }

  /**
   * Apply the selection strategy based on intervention type.
   *
   * HARD_STOP:      breathing card + 1 calming video (meditation/nature/animals)
   * BALANCE_INJECT: 1 calming video + 1 factual card
   * SOFT_NUDGE:     1 cute animal video (most accessible, least intrusive)
   *
   * @param {Array}  pool         - Eligible content items
   * @param {string} intervention - Intervention type
   * @returns {Array}             - Selected items (1-2)
   */
  function pickByStrategy(pool, intervention) {
    const breathing = pool.filter(function(i) { return i.type === 'breathing'; });
    const factual   = pool.filter(function(i) { return i.type === 'factual_card'; });
    const uplifting = pool.filter(function(i) { return i.type === 'uplifting'; });

    // Shuffle videos for variety across sessions
    const videos = pool
      .filter(function(i) { return i.type === 'video_suggestion'; })
      .sort(function() { return Math.random() - 0.5; });

    // Prefer calming categories for hard stops
    const calmVideo = videos.find(function(v) {
      return ['meditation', 'cute_animals', 'nature'].indexOf(v.category) !== -1;
    }) || videos[0];

    var selected = [];

    if (intervention === 'HARD_STOP') {
      // Breathing prompt is most important -- show it first
      if (breathing[0]) selected.push(breathing[0]);
      if (calmVideo)    selected.push(calmVideo);
      else if (factual[0]) selected.push(factual[0]);
      selected = selected.slice(0, 2);

    } else if (intervention === 'BALANCE_INJECT') {
      if (calmVideo)    selected.push(calmVideo);
      if (factual[0])   selected.push(factual[0]);
      else if (uplifting[0]) selected.push(uplifting[0]);
      selected = selected.slice(0, 2);
      if (selected.length === 0) selected = pool.slice(0, 2);

    } else {
      // SOFT_NUDGE: single item, prefer cute animals (most accessible)
      var cuteVideo = videos.find(function(v) { return v.category === 'cute_animals'; });
      var chosen    = cuteVideo || videos[0] || pool[Math.floor(Math.random() * pool.length)];
      if (chosen) selected = [chosen];
    }

    // Mark selected items as seen to avoid repetition this session
    selected.forEach(function(item) { seenContentIds.add(item.id); });
    return selected;
  }


  // =========================================================================
  // ABOUT MODAL
  // =========================================================================

  /**
   * Build and show the "About SOMER" information modal.
   *
   * Uses a modal (not a navigation) because YouTube intercepts all
   * anchor tag clicks and prevents external navigation.
   *
   * The modal is appended to document.body and removed when dismissed.
   */
  function buildAboutModal() {
    // Remove any existing modal before creating a new one
    var existing = document.querySelector('.somer-about-modal');
    if (existing) existing.remove();

    var modal = document.createElement('div');
    modal.className = 'somer-about-modal';
    modal.innerHTML = [
      '<div class="somer-about-modal__backdrop"></div>',
      '<div class="somer-about-modal__box">',
        '<div class="somer-about-modal__header">',
          '<span class="somer-about-modal__logo">SOMER</span>',
          '<button class="somer-about-modal__close" aria-label="Close">X</button>',
        '</div>',
        '<div class="somer-about-modal__body">',
          '<h2 class="somer-about-modal__title">SOcial Media Emotional Regulator</h2>',
          '<p class="somer-about-modal__desc">',
            'SOMER monitors your feed in real time and detects when content is becoming ',
            'emotionally overwhelming, before a harmful spiral takes hold.',
          '</p>',
          '<div class="somer-about-modal__steps">',
            '<div class="somer-about-modal__step">',
              '<div class="somer-about-modal__step-icon">ELS</div>',
              '<div>',
                '<strong>Scores every post</strong>',
                '<p>Each video or post gets an Emotion Load Score (ELS) from 0 to 100.</p>',
              '</div>',
            '</div>',
            '<div class="somer-about-modal__step">',
              '<div class="somer-about-modal__step-icon">~</div>',
              '<div>',
                '<strong>Detects spirals</strong>',
                '<p>Three consecutive heavy posts trigger a spiral. SOMER intervenes before you feel it.</p>',
              '</div>',
            '</div>',
            '<div class="somer-about-modal__step">',
              '<div class="somer-about-modal__step-icon">=</div>',
              '<div>',
                '<strong>Rebalances your feed</strong>',
                '<p>Injects factual context, calming videos, or a breathing reset right in your feed.</p>',
              '</div>',
            '</div>',
            '<div class="somer-about-modal__step">',
              '<div class="somer-about-modal__step-icon">*</div>',
              '<div>',
                '<strong>100% private</strong>',
                '<p>All scoring happens on your device. No post content ever leaves your browser.</p>',
              '</div>',
            '</div>',
          '</div>',
          '<div class="somer-about-modal__footer">',
            '<span class="somer-about-modal__version">SOMER v1.6 -- Built for youth wellbeing</span>',
          '</div>',
        '</div>',
      '</div>',
    ].join('');

    // Close on backdrop click
    modal.querySelector('.somer-about-modal__backdrop').addEventListener('click', function() {
      modal.remove();
    });
    // Close on X button click
    modal.querySelector('.somer-about-modal__close').addEventListener('click', function() {
      modal.remove();
    });
    // Close on Escape key
    var escHandler = function(e) {
      if (e.key === 'Escape') {
        modal.remove();
        document.removeEventListener('keydown', escHandler);
      }
    };
    document.addEventListener('keydown', escHandler);

    document.body.appendChild(modal);
  }


  // =========================================================================
  // FEEDBACK HANDLING
  // =========================================================================

  /**
   * Wire up the thumbs up / thumbs down feedback buttons on a card.
   * On click: animates the feedback section and records the vote.
   *
   * @param {HTMLElement} card   - The card element containing feedback buttons
   * @param {string}      itemId - The content item ID for storage
   */
  function wireFeedback(card, itemId) {
    var feedbackEl = card.querySelector('.somer-card__feedback');
    if (!feedbackEl) return;

    card.querySelectorAll('.somer-card__btn').forEach(function(btn) {
      // Scale up on hover for discoverability
      btn.addEventListener('mouseenter', function() {
        btn.style.transform = 'scale(1.1)';
      });
      btn.addEventListener('mouseleave', function() {
        btn.style.transform = 'scale(1.0)';
      });

      btn.addEventListener('click', function(e) {
        e.stopPropagation();
        var feedback = btn.dataset.feedback;
        recordFeedback(itemId, feedback);

        // Animate out the buttons and show thank-you message
        feedbackEl.style.opacity    = '0';
        feedbackEl.style.transform  = 'translateY(-4px)';
        feedbackEl.style.transition = 'all 0.2s ease';

        setTimeout(function() {
          var isYes = feedback === 'yes';
          feedbackEl.innerHTML =
            '<span class="somer-card__thanks">'
            + (isYes ? 'Glad it helped!' : 'Thanks -- we will improve')
            + '</span>';
          feedbackEl.style.opacity   = '1';
          feedbackEl.style.transform = 'translateY(0)';
        }, 200);
      });
    });
  }


  // =========================================================================
  // CARD BUILDERS
  // =========================================================================

  /**
   * Build a standard balance content card (factual, uplifting, or breathing).
   *
   * @param {object}  item    - Content item from balance-content.json
   * @param {boolean} isFirst - Whether this is the first card in a sequence
   * @returns {HTMLElement}
   */
  function buildCard(item, isFirst) {
    var card = document.createElement('div');
    card.className = 'somer-card somer-card--' + item.type + (isFirst ? ' somer-card--first' : '');
    card.setAttribute('data-somer-id', item.id);

    var typeLabels = {
      factual_card: 'Context & Facts',
      uplifting:    'Something Uplifting',
      breathing:    'Take a Breath',
    };
    var typeLabel = typeLabels[item.type] || 'SOMER';

    card.innerHTML = [
      '<div class="somer-card__header">',
        '<div class="somer-card__brand">',
          '<span class="somer-card__logo">SOMER</span>',
          '<span class="somer-card__type">' + typeLabel + '</span>',
        '</div>',
        '<button class="somer-card__close" aria-label="Dismiss">X</button>',
      '</div>',
      '<div class="somer-card__body">',
        '<h3 class="somer-card__title">' + escapeHtml(item.title) + '</h3>',
        '<p class="somer-card__text">' + escapeHtml(item.body) + '</p>',
      '</div>',
      '<div class="somer-card__footer">',
        '<div class="somer-card__feedback">',
          '<span class="somer-card__feedback-label">Was this helpful?</span>',
          '<button class="somer-card__btn somer-card__btn--yes" data-feedback="yes" title="Yes, this helped">Yes</button>',
          '<button class="somer-card__btn somer-card__btn--no" data-feedback="no" title="Not helpful">No</button>',
        '</div>',
        '<button class="somer-card__learn" type="button" title="Learn about SOMER">About SOMER</button>',
      '</div>',
    ].join('');

    // Dismiss button
    card.querySelector('.somer-card__close').addEventListener('click', function(e) {
      e.stopPropagation();
      card.style.opacity    = '0';
      card.style.transform  = 'translateY(-8px)';
      card.style.transition = 'all 0.3s ease';
      setTimeout(function() { card.remove(); }, 300);
    });

    // About SOMER button -- opens modal (not a link, YouTube blocks link navigation)
    card.querySelector('.somer-card__learn').addEventListener('click', function(e) {
      e.preventDefault();
      e.stopPropagation();
      buildAboutModal();
    });

    wireFeedback(card, item.id);
    return card;
  }

  /**
   * Build a video suggestion card with clickable thumbnail.
   *
   * Uses an anchor tag (<a href="..." target="_blank">) for the video container
   * rather than a div + window.open(), because YouTube intercepts div click
   * events and blocks window.open(). Browsers always trust <a> navigation.
   *
   * @param {object}  item    - Video suggestion item from balance-content.json
   * @param {boolean} isFirst - Whether this is the first card
   * @returns {HTMLElement}
   */
  function buildVideoCard(item, isFirst) {
    var card = document.createElement('div');
    card.className = 'somer-card somer-card--video' + (isFirst ? ' somer-card--first' : '');
    card.setAttribute('data-somer-id', item.id);

    var categoryLabels = {
      cute_animals: 'Cute Animals',
      meditation:   'Calm and Meditation',
      nature:       'Nature',
      wholesome:    'Wholesome',
    };
    var categoryLabel = categoryLabels[item.category] || 'Take a Break';

    var moodLabels = {
      instant_joy: 'Instant Mood Boost',
      warm_fuzzy:  'Warm and Fuzzy',
      calm_reset:  'Calm Reset',
      deep_calm:   'Deep Calm',
      wonder:      'Sense of Wonder',
    };
    var moodLabel = moodLabels[item.moodTag] || 'Good for You';

    // YouTube provides thumbnail images at predictable URLs by video ID
    var thumbUrl = 'https://img.youtube.com/vi/' + item.videoId + '/mqdefault.jpg';
    var videoUrl = 'https://www.youtube.com/watch?v=' + item.videoId;

    card.innerHTML = [
      '<div class="somer-card__header">',
        '<div class="somer-card__brand">',
          '<span class="somer-card__logo">SOMER</span>',
          '<span class="somer-card__type">' + categoryLabel + '</span>',
        '</div>',
        '<button class="somer-card__close" aria-label="Dismiss">X</button>',
      '</div>',
      // <a> tag handles click navigation -- YouTube cannot intercept this
      '<a class="somer-video__container" href="' + videoUrl + '" target="_blank" rel="noopener noreferrer">',
        '<div class="somer-video__thumb-wrap">',
          '<img class="somer-video__thumb"',
          '     src="' + thumbUrl + '"',
          '     alt="' + escapeHtml(item.title) + '"',
          '     loading="lazy" />',
          '<div class="somer-video__play">Play</div>',
          '<span class="somer-video__duration">' + (item.duration || '') + '</span>',
        '</div>',
        '<div class="somer-video__info">',
          '<div class="somer-video__mood">' + moodLabel + '</div>',
          '<h3 class="somer-video__title">' + escapeHtml(item.title) + '</h3>',
          '<p class="somer-video__body">' + escapeHtml(item.body) + '</p>',
          '<div class="somer-video__meta">',
            '<span class="somer-video__channel">' + escapeHtml(item.channelName || 'YouTube') + '</span>',
            '<span class="somer-video__cta">Watch on YouTube</span>',
          '</div>',
        '</div>',
      '</a>',
      '<div class="somer-card__footer">',
        '<div class="somer-card__feedback">',
          '<span class="somer-card__feedback-label">Was this helpful?</span>',
          '<button class="somer-card__btn somer-card__btn--yes" data-feedback="yes">Yes</button>',
          '<button class="somer-card__btn somer-card__btn--no" data-feedback="no">No</button>',
        '</div>',
        '<button class="somer-card__learn" type="button">About SOMER</button>',
      '</div>',
    ].join('');

    // Track video clicks for analytics (navigation handled by <a> tag)
    card.querySelector('.somer-video__container').addEventListener('click', function() {
      recordFeedback(item.id, 'video_clicked');
    });

    // Dismiss button
    card.querySelector('.somer-card__close').addEventListener('click', function(e) {
      e.stopPropagation();
      card.style.opacity    = '0';
      card.style.transform  = 'translateY(-8px)';
      card.style.transition = 'all 0.3s ease';
      setTimeout(function() { card.remove(); }, 300);
    });

    // About modal
    card.querySelector('.somer-card__learn').addEventListener('click', function(e) {
      e.preventDefault();
      e.stopPropagation();
      buildAboutModal();
    });

    wireFeedback(card, item.id);
    return card;
  }

  /**
   * Build the fullscreen breathing overlay shown on HARD_STOP interventions.
   * Includes a 30-second breathing animation and auto-dismisses after 30 seconds.
   *
   * @returns {HTMLElement}
   */
  function buildBreathingOverlay() {
    var overlay = document.createElement('div');
    overlay.className = 'somer-overlay';
    overlay.innerHTML = [
      '<div class="somer-overlay__box">',
        '<div class="somer-overlay__brand">SOMER</div>',
        '<div class="somer-overlay__title">Take a moment</div>',
        '<div class="somer-overlay__subtitle">',
          'Your feed has been quite heavy.<br>',
          'A 30-second reset before you continue.',
        '</div>',
        '<div class="somer-breathing">',
          '<div class="somer-breathing__circle">',
            '<span class="somer-breathing__text">Breathe in</span>',
          '</div>',
          '<div class="somer-breathing__instruction">Follow the circle</div>',
        '</div>',
        '<div class="somer-overlay__steps">',
          '<span>IN -- 4s</span>',
          '<span>HOLD -- 4s</span>',
          '<span>OUT -- 6s</span>',
        '</div>',
        '<button class="somer-overlay__skip">Continue scrolling</button>',
        '<div class="somer-overlay__feedback">',
          '<span class="somer-overlay__feedback-label">Was this helpful?</span>',
          '<button class="somer-overlay__btn somer-overlay__btn--yes" data-feedback="yes">Yes</button>',
          '<button class="somer-overlay__btn somer-overlay__btn--no" data-feedback="no">No</button>',
        '</div>',
        '<button class="somer-overlay__about" type="button">About SOMER</button>',
        '<p class="somer-overlay__note">',
          'All processing happens on your device. No data leaves your browser.',
        '</p>',
      '</div>',
    ].join('');

    // Continue scrolling button
    overlay.querySelector('.somer-overlay__skip').addEventListener('click', function() {
      overlay.style.opacity    = '0';
      overlay.style.transition = 'opacity 0.4s ease';
      setTimeout(function() { overlay.remove(); }, 400);
    });

    // About SOMER button
    overlay.querySelector('.somer-overlay__about').addEventListener('click', function(e) {
      e.stopPropagation();
      buildAboutModal();
    });

    // Feedback buttons on overlay
    var overlayFeedback = overlay.querySelector('.somer-overlay__feedback');
    overlay.querySelectorAll('.somer-overlay__btn').forEach(function(btn) {
      btn.addEventListener('mouseenter', function() { btn.style.transform = 'scale(1.08)'; });
      btn.addEventListener('mouseleave', function() { btn.style.transform = 'scale(1.0)'; });
      btn.addEventListener('click', function(e) {
        e.stopPropagation();
        var feedback = btn.dataset.feedback;
        recordFeedback('overlay_breathing', feedback);
        overlayFeedback.style.opacity    = '0';
        overlayFeedback.style.transition = 'opacity 0.2s';
        setTimeout(function() {
          overlayFeedback.innerHTML =
            '<span style="color:#2ECC9E;font-weight:600;font-size:14px">'
            + (feedback === 'yes' ? 'Glad it helped!' : 'Thanks -- we will improve')
            + '</span>';
          overlayFeedback.style.opacity = '1';
        }, 200);
      });
    });

    // Auto-dismiss after 30 seconds if user does not interact
    setTimeout(function() {
      if (overlay.parentNode) {
        overlay.style.opacity    = '0';
        overlay.style.transition = 'opacity 0.4s ease';
        setTimeout(function() { overlay.remove(); }, 400);
      }
    }, 30000);

    return overlay;
  }

  /**
   * Build a soft nudge banner (small, non-intrusive, auto-dismisses).
   * Used for SOFT_NUDGE interventions.
   *
   * @param {object} item - Content item
   * @returns {HTMLElement}
   */
  function buildSoftNudge(item) {
    var nudge = document.createElement('div');
    nudge.className = 'somer-nudge';
    nudge.innerHTML = [
      '<span class="somer-nudge__icon">SOMER</span>',
      '<span class="somer-nudge__text">',
        '<strong>' + escapeHtml(item.title) + '</strong>',
        ' -- ' + escapeHtml(item.body.slice(0, 80)) + '...',
      '</span>',
      '<div class="somer-nudge__actions">',
        '<button class="somer-nudge__feedback" data-feedback="yes" title="Helpful">+</button>',
        '<button class="somer-nudge__feedback" data-feedback="no"  title="Not helpful">-</button>',
        '<button class="somer-nudge__close" title="Dismiss">X</button>',
      '</div>',
    ].join('');

    nudge.querySelectorAll('.somer-nudge__feedback').forEach(function(btn) {
      btn.addEventListener('click', function(e) {
        e.stopPropagation();
        recordFeedback(item.id, btn.dataset.feedback);
        nudge.querySelector('.somer-nudge__actions').innerHTML =
          '<span style="font-size:12px;color:#2ECC9E">'
          + (btn.dataset.feedback === 'yes' ? 'Thanks!' : 'Noted')
          + '</span>';
        setTimeout(function() { nudge.remove(); }, 1500);
      });
    });

    nudge.querySelector('.somer-nudge__close').addEventListener('click', function() {
      nudge.remove();
    });

    // Auto-dismiss after 8 seconds
    setTimeout(function() { nudge.remove(); }, 8000);
    return nudge;
  }


  // =========================================================================
  // PUBLIC INJECT API
  // =========================================================================

  /**
   * Inject balance content before the specified anchor element in the DOM.
   *
   * @param {string}      intervention  - 'SOFT_NUDGE', 'BALANCE_INJECT', or 'HARD_STOP'
   * @param {HTMLElement} anchorElement - Feed item to inject before
   * @param {object}      options       - { ageGroup, language, platform }
   */
  async function inject(intervention, anchorElement, options) {
    if (!anchorElement) return;
    options = options || {};
    await loadLibrary();

    var ageGroup = options.ageGroup || 'teen';
    var language = options.language || 'en';
    var platform = options.platform || 'unknown';

    var contentItems = selectContent(intervention, ageGroup, language);
    if (!contentItems.length) {
      console.warn('[SOMER Injector] No content available for injection');
      return;
    }

    // Fullscreen breathing overlay for critical interventions
    if (intervention === 'HARD_STOP') {
      var overlayEl = buildBreathingOverlay();
      document.body.appendChild(overlayEl);
    }

    // Soft nudge: insert small banner only, no full cards
    if (intervention === 'SOFT_NUDGE') {
      var nudgeEl = buildSoftNudge(contentItems[0]);
      if (anchorElement.parentNode) {
        anchorElement.parentNode.insertBefore(nudgeEl, anchorElement);
      }
      return;
    }

    // Balance inject: insert full content cards
    contentItems.forEach(function(item, i) {
      // Route to the appropriate card builder based on content type
      var cardEl = item.type === 'video_suggestion'
        ? buildVideoCard(item, i === 0)
        : buildCard(item, i === 0);

      if (anchorElement.parentNode) {
        anchorElement.parentNode.insertBefore(cardEl, anchorElement);
      }
    });

    recordInjection(platform, intervention, contentItems.map(function(i) { return i.id; }));
  }


  // =========================================================================
  // STORAGE
  // =========================================================================

  /**
   * Record a user's feedback vote (yes/no) for a content item.
   * Stored in chrome.storage.local, max 200 entries (rolling).
   *
   * @param {string} contentId - The content item ID
   * @param {string} feedback  - 'yes', 'no', or 'video_clicked'
   */
  function recordFeedback(contentId, feedback) {
    if (typeof chrome === 'undefined' || !chrome.storage) return;
    chrome.storage.local.get(['somer_feedback'], function(data) {
      var log = data.somer_feedback || [];
      log.push({ contentId: contentId, feedback: feedback, ts: Date.now() });
      chrome.storage.local.set({ somer_feedback: log.slice(-200) });
    });
  }

  /**
   * Record an injection event for analytics.
   * Stored in chrome.storage.local, max 200 entries (rolling).
   *
   * @param {string}   platform     - 'youtube', 'instagram', etc.
   * @param {string}   intervention - Intervention type
   * @param {string[]} contentIds   - IDs of injected content items
   */
  function recordInjection(platform, intervention, contentIds) {
    if (typeof chrome === 'undefined' || !chrome.storage) return;
    chrome.storage.local.get(['somer_injections'], function(data) {
      var log = data.somer_injections || [];
      log.push({
        platform:     platform,
        intervention: intervention,
        contentIds:   contentIds,
        ts:           Date.now(),
      });
      chrome.storage.local.set({ somer_injections: log.slice(-200) });
    });
  }


  // =========================================================================
  // UTILITIES
  // =========================================================================

  /**
   * Escape HTML special characters to prevent XSS when inserting content
   * from the JSON library into the DOM via innerHTML.
   *
   * @param {string} str - Raw string
   * @returns {string}   - HTML-safe string
   */
  function escapeHtml(str) {
    var div = document.createElement('div');
    div.appendChild(document.createTextNode(str || ''));
    return div.innerHTML;
  }

  /**
   * Reset the session deduplication set.
   * Called when the user clicks "I feel better" in the popup.
   */
  function resetSession() {
    seenContentIds.clear();
  }

  // Expose public API
  return { inject, resetSession, loadLibrary };

})();

window.SOMER_INJECTOR = SOMER_INJECTOR;
