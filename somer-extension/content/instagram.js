/**
 * SOMER — Instagram Content Script
 * Observes the Instagram feed DOM for new posts, extracts text,
 * scores them through the ELS pipeline, and injects balance content when needed.
 *
 * DOM Strategy:
 *   Instagram renders posts as <article> elements inside a scrollable container.
 *   We use IntersectionObserver to detect posts entering the viewport,
 *   then MutationObserver to catch dynamically loaded content.
 *
 * Selectors (as of 2025 — Instagram updates these; see SELECTOR_CONFIG):
 *   Feed post:       article[role="presentation"]
 *   Caption:         h1 (inside article) or ._a9zs span
 *   Reel caption:    span[class*="x193iq5w"] (fragile — OCR fallback)
 *   Comment text:    (excluded — too noisy)
 */

(function () {
  'use strict';

  //  Guard: only run on feed pages 
  const FEED_PATHS = ['/', '/reels/', '/explore/'];
  const isOnFeed = FEED_PATHS.some(p =>
    window.location.pathname === p || window.location.pathname.startsWith(p)
  );
  if (!isOnFeed) return;

  console.log('[SOMER Instagram] Content script initialised.');
  SOMER_SPIRAL.setPlatform('instagram');

  //  Selector Config (update here if Instagram changes DOM) 
  const SEL = {
    feedContainer: 'main[role="main"]',
    post:          'article[role="presentation"]',
    caption:       [
      '._a9zs',                    // caption text span (common)
      'h1',                        // alt caption location
      '[data-testid="post-comment-root"] span',
      'span[class*="x193iq5w"]',   // Reels caption
    ].join(', '),
    altText: 'img[alt]:not([alt=""])',
  };

  //  State 
  const scoredPosts  = new WeakSet(); // track already-scored article elements
  const settings     = { ageGroup: 'teen', language: 'en', enabled: true };

  //  Load user settings 
  chrome.storage.local.get(['somer_settings'], (data) => {
    if (data.somer_settings) Object.assign(settings, data.somer_settings);
  });
  chrome.storage.onChanged.addListener((changes) => {
    if (changes.somer_settings) Object.assign(settings, changes.somer_settings.newValue);
  });

  //  Text Extraction 

  function extractText(articleEl) {
    const parts = [];

    // Caption text
    const captionEls = articleEl.querySelectorAll(SEL.caption);
    captionEls.forEach(el => {
      const t = el.innerText?.trim();
      if (t && t.length > 3 && !parts.includes(t)) parts.push(t);
    });

    // Image alt text (accessibility captions describe image content)
    const imgEls = articleEl.querySelectorAll(SEL.altText);
    imgEls.forEach(img => {
      const alt = img.getAttribute('alt')?.trim();
      if (alt && alt.length > 5) parts.push(alt);
    });

    return parts.join(' ').slice(0, 2000); // cap at 2000 chars
  }

  function generatePostId(articleEl) {
    // Try to extract post ID from URL within the article (links to /p/xxxx/)
    const link = articleEl.querySelector('a[href*="/p/"], a[href*="/reel/"]');
    if (link) {
      const match = link.href.match(/\/(p|reel)\/([A-Za-z0-9_-]+)/);
      if (match) return `ig_${match[2]}`;
    }
    // Fallback: positional ID based on content hash
    const text = articleEl.innerText?.slice(0, 50) || '';
    return `ig_${hashStr(text)}_${Date.now()}`;
  }

  function hashStr(str) {
    let hash = 0;
    for (let i = 0; i < str.length; i++) {
      hash = ((hash << 5) - hash) + str.charCodeAt(i);
      hash |= 0;
    }
    return Math.abs(hash).toString(36);
  }

  //  Pipeline Execution 

  async function processPost(articleEl) {
    if (!settings.enabled)  return;
    if (scoredPosts.has(articleEl)) return;
    scoredPosts.add(articleEl);

    const text = extractText(articleEl);
    if (!text || text.length < 10) return;

    const postId   = generatePostId(articleEl);
    const elsScore = await SOMER_ELS.score(text, postId);

    console.log(`[SOMER IG] ${postId} | ELS: ${elsScore.rawScore} (${elsScore.level}) | "${text.slice(0,60)}..."`);

    const { intervention } = SOMER_SPIRAL.process(elsScore);

    if (intervention !== 'NONE') {
      // Find the next sibling article to inject before (we inject before the NEXT post)
      const nextPost = findNextPost(articleEl);
      const anchor   = nextPost || articleEl;

      await SOMER_INJECTOR.inject(intervention, anchor, {
        ageGroup: settings.ageGroup,
        language: settings.language,
        platform: 'instagram',
      });

      // Notify background for badge update
      chrome.runtime.sendMessage({
        type: 'SOMER_INTERVENTION',
        payload: { platform: 'instagram', intervention, els: elsScore.rawScore },
      });
    }
  }

  function findNextPost(articleEl) {
    let sibling = articleEl.nextElementSibling;
    while (sibling) {
      if (sibling.matches(SEL.post) || sibling.querySelector(SEL.post)) {
        return sibling.matches(SEL.post) ? sibling : sibling.querySelector(SEL.post);
      }
      sibling = sibling.nextElementSibling;
    }
    return null;
  }

  //  Viewport Observer 
  // Only process posts when they are ~80% visible (user is actually reading them)

  const intersectionObserver = new IntersectionObserver((entries) => {
    entries.forEach(entry => {
      if (entry.isIntersecting && entry.intersectionRatio >= 0.6) {
        processPost(entry.target);
      }
    });
  }, { threshold: 0.6 });

  function observePost(el) {
    if (el.matches(SEL.post) && !scoredPosts.has(el)) {
      intersectionObserver.observe(el);
    }
  }

  //  Mutation Observer 
  // Catches dynamically loaded posts as user scrolls

  const mutationObserver = new MutationObserver((mutations) => {
    mutations.forEach(mutation => {
      mutation.addedNodes.forEach(node => {
        if (node.nodeType !== Node.ELEMENT_NODE) return;
        // The added node itself might be a post
        if (node.matches?.(SEL.post)) {
          observePost(node);
        }
        // Or it might contain posts
        node.querySelectorAll?.(SEL.post).forEach(observePost);
      });
    });
  });

  //  Initialise 

  function init() {
    // Observe existing posts
    document.querySelectorAll(SEL.post).forEach(observePost);

    // Watch for new posts
    const container = document.querySelector(SEL.feedContainer) || document.body;
    mutationObserver.observe(container, { childList: true, subtree: true });

    // Handle Instagram's SPA navigation (pushState)
    let lastPath = window.location.pathname;
    setInterval(() => {
      if (window.location.pathname !== lastPath) {
        lastPath = window.location.pathname;
        const onFeed = FEED_PATHS.some(p =>
          window.location.pathname === p || window.location.pathname.startsWith(p)
        );
        if (onFeed) {
          SOMER_SPIRAL.reset();
          SOMER_INJECTOR.resetSession();
          // Re-observe after navigation settles
          setTimeout(() => {
            document.querySelectorAll(SEL.post).forEach(observePost);
          }, 1500);
        }
      }
    }, 1000);
  }

  // Wait for DOM to be ready
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  // Listen for messages from popup (e.g., toggle)
  chrome.runtime.onMessage.addListener((msg) => {
    if (msg.type === 'SOMER_TOGGLE') {
      settings.enabled = msg.payload.enabled;
    }
    if (msg.type === 'SOMER_RESET_SESSION') {
      SOMER_SPIRAL.reset();
      SOMER_INJECTOR.resetSession();
    }
  });

})();
