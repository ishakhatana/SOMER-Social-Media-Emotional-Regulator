/**
 * SOMER — YouTube Content Script
 * Watches the YouTube recommendation feed and video autoplay chain.
 * Supports: Regular videos (/watch), YouTube Shorts (/shorts/), Live (/live/)
 */

(function () {
  'use strict';

  console.log('[SOMER YouTube] Content script initialised.');
  SOMER_SPIRAL.setPlatform('youtube');

  //  Selector Config 
  const SEL = {
    homeFeedItem:    'ytd-rich-item-renderer',
    sidebarItem:     'ytd-compact-video-renderer',
    videoTitle:      '#video-title, h3.title',
    channelName:     '#channel-name a, #text.ytd-channel-name',
    descriptionSnip: '#description-text, #snippet-text',
    liveCaption:     '.captions-text span',
    upNextPanel:     '#secondary #items',
    playerTitle:     '.ytp-title-link',
  };

  const scoredItems = new WeakSet();
  const settings    = { ageGroup: 'teen', language: 'en', enabled: true };

  //  Settings 
  chrome.storage.local.get(['somer_settings'], (data) => {
    if (data.somer_settings) Object.assign(settings, data.somer_settings);
  });
  chrome.storage.onChanged.addListener((changes) => {
    if (changes.somer_settings) Object.assign(settings, changes.somer_settings.newValue);
  });

  //  URL helpers 

  function getCurrentVideoId() {
    // Regular video: /watch?v=VIDEO_ID
    const watchMatch = location.search.match(/[?&]v=([A-Za-z0-9_-]+)/);
    if (watchMatch) return watchMatch[1];

    // YouTube Shorts: /shorts/VIDEO_ID
    const shortsMatch = location.pathname.match(/^\/shorts\/([A-Za-z0-9_-]+)/);
    if (shortsMatch) return `shorts_${shortsMatch[1]}`;

    // Live stream: /live/VIDEO_ID
    const liveMatch = location.pathname.match(/^\/live\/([A-Za-z0-9_-]+)/);
    if (liveMatch) return `live_${liveMatch[1]}`;

    return '';
  }

  function isContentPage() {
    return location.pathname.startsWith('/watch')
      || location.pathname.startsWith('/shorts/')
      || location.pathname.startsWith('/live/');
  }

  function isShorts() {
    return location.pathname.startsWith('/shorts/');
  }

  //  Text Extraction 

  function extractText(itemEl) {
    const parts = [];
    const titleEl = itemEl.querySelector(SEL.videoTitle);
    if (titleEl?.innerText?.trim()) parts.push(titleEl.innerText.trim());
    const channelEl = itemEl.querySelector(SEL.channelName);
    if (channelEl?.innerText?.trim()) parts.push(channelEl.innerText.trim());
    const descEl = itemEl.querySelector(SEL.descriptionSnip);
    if (descEl?.innerText?.trim()) parts.push(descEl.innerText.trim());
    return parts.join(' ').slice(0, 1500);
  }

  function extractCurrentVideoText() {
    const parts = [];
    const playerTitle = document.querySelector(SEL.playerTitle);
    if (playerTitle?.innerText) parts.push(playerTitle.innerText.trim());
    const pageTitle = document.title.replace(' - YouTube', '').trim();
    if (pageTitle && pageTitle !== 'YouTube') parts.push(pageTitle);
    const captions = document.querySelectorAll(SEL.liveCaption);
    const captionText = Array.from(captions).map(el => el.innerText).join(' ').trim();
    if (captionText) parts.push(captionText.slice(0, 500));
    return parts.join(' ').slice(0, 2000);
  }

  function extractShortsText() {
    const parts = [];

    // Try several known Shorts title locations
    const titleCandidates = [
      'ytd-reel-video-renderer #title',
      'ytd-shorts #title',
      'h2.title',
      '#shorts-container h2',
    ];
    for (const sel of titleCandidates) {
      const el = document.querySelector(sel);
      if (el?.innerText?.trim()) { parts.push(el.innerText.trim()); break; }
    }

    // Description / caption text
    const descCandidates = [
      'ytd-reel-video-renderer #description',
      '#shorts-container .description',
    ];
    for (const sel of descCandidates) {
      const el = document.querySelector(sel);
      if (el?.innerText?.trim()) { parts.push(el.innerText.trim()); break; }
    }

    // Always use page title as reliable fallback
    const pageTitle = document.title
      .replace(/#shorts/gi, '')
      .replace('- YouTube', '')
      .trim();
    if (pageTitle && pageTitle !== 'YouTube') parts.push(pageTitle);

    return parts.join(' ').slice(0, 1500);
  }

  function generateItemId(itemEl) {
    const link = itemEl.querySelector('a[href*="watch?v="]');
    if (link) {
      const match = link.href.match(/v=([A-Za-z0-9_-]+)/);
      if (match) return `yt_${match[1]}`;
    }
    const title = itemEl.querySelector(SEL.videoTitle)?.innerText?.slice(0, 30) || '';
    let hash = 0;
    for (let i = 0; i < title.length; i++) { hash = ((hash << 5) - hash) + title.charCodeAt(i); hash |= 0; }
    return `yt_${Math.abs(hash).toString(36)}_${Date.now()}`;
  }

  //  Pipeline: Feed item 

  async function processItem(itemEl, context = 'feed') {
    if (!settings.enabled)    return;
    if (scoredItems.has(itemEl)) return;
    scoredItems.add(itemEl);

    const text = extractText(itemEl);
    if (!text || text.length < 8) return;

    const itemId   = generateItemId(itemEl);
    const elsScore = await SOMER_ELS.score(text, itemId);
    console.log(`[SOMER YT] ${itemId} (${context}) | ELS: ${elsScore.rawScore} (${elsScore.level}) | "${text.slice(0,60)}..."`);

    const { intervention } = SOMER_SPIRAL.process(elsScore);
    if (intervention !== 'NONE') {
      const anchor = findNextSidebarItem(itemEl) || itemEl;
      await SOMER_INJECTOR.inject(intervention, anchor, {
        ageGroup: settings.ageGroup,
        language: settings.language,
        platform: 'youtube',
      });
      if (intervention === 'HARD_STOP') pauseAutoplay();
      chrome.runtime.sendMessage({
        type: 'SOMER_INTERVENTION',
        payload: { platform: 'youtube', intervention, els: elsScore.rawScore },
      });
    }
  }

  //  Pipeline: Current video / Short 

  async function processCurrentContent() {
    if (!settings.enabled) return;

    const onShorts = isShorts();
    const text     = onShorts ? extractShortsText() : extractCurrentVideoText();

    if (!text || text.length < 5) {
      console.log('[SOMER YT] No text extracted yet — will retry.');
      return;
    }

    const videoId  = getCurrentVideoId();
    const elsScore = await SOMER_ELS.score(text, `yt_current_${videoId}`);
    const context  = onShorts ? 'Short' : 'Video';

    console.log(`[SOMER YT] ${context} | ELS: ${elsScore.rawScore} (${elsScore.level}) | "${text.slice(0, 60)}..."`);

    const { intervention } = SOMER_SPIRAL.process(elsScore);

    if (intervention === 'HARD_STOP' || intervention === 'BALANCE_INJECT') {
      if (onShorts) {
        // For Shorts: inject after the action buttons panel
        const anchor =
          document.querySelector('ytd-reel-video-renderer #actions') ||
          document.querySelector('#shorts-container') ||
          document.body;
        await SOMER_INJECTOR.inject(intervention, anchor, {
          ageGroup: settings.ageGroup, language: settings.language, platform: 'youtube_shorts',
        });
      } else {
        // For regular video: inject into sidebar Up Next panel
        const upNext = document.querySelector(SEL.upNextPanel);
        const firstItem = upNext?.querySelector(SEL.sidebarItem);
        if (firstItem) {
          await SOMER_INJECTOR.inject(intervention, firstItem, {
            ageGroup: settings.ageGroup, language: settings.language, platform: 'youtube',
          });
        }
      }
      chrome.runtime.sendMessage({
        type: 'SOMER_INTERVENTION',
        payload: { platform: onShorts ? 'youtube_shorts' : 'youtube', intervention, els: elsScore.rawScore },
      });
    }
  }

  function findNextSidebarItem(itemEl) {
    let sibling = itemEl.nextElementSibling;
    while (sibling) {
      if (sibling.matches(SEL.sidebarItem)) return sibling;
      const inner = sibling.querySelector(SEL.sidebarItem);
      if (inner) return inner;
      sibling = sibling.nextElementSibling;
    }
    return null;
  }

  function pauseAutoplay() {
    const toggle = document.querySelector('.ytp-autonav-toggle-button[aria-checked="true"]');
    if (toggle) {
      toggle.click();
      console.log('[SOMER YT] Autoplay paused due to critical ELS.');
      setTimeout(() => {
        const reEnable = document.querySelector('.ytp-autonav-toggle-button[aria-checked="false"]');
        if (reEnable) reEnable.click();
      }, 120000);
    }
  }

  //  Observers 

  const intersectionObserver = new IntersectionObserver((entries) => {
    entries.forEach(entry => {
      if (entry.isIntersecting && entry.intersectionRatio >= 0.5) {
        const context = entry.target.matches(SEL.homeFeedItem) ? 'feed' : 'sidebar';
        processItem(entry.target, context);
      }
    });
  }, { threshold: 0.5 });

  function observeItem(el) {
    if (!scoredItems.has(el)) intersectionObserver.observe(el);
  }

  const mutationObserver = new MutationObserver((mutations) => {
    mutations.forEach(mutation => {
      mutation.addedNodes.forEach(node => {
        if (node.nodeType !== Node.ELEMENT_NODE) return;
        [SEL.homeFeedItem, SEL.sidebarItem].forEach(sel => {
          if (node.matches?.(sel)) observeItem(node);
          node.querySelectorAll?.(sel).forEach(observeItem);
        });
      });
    });
  });

  //  Navigation Handler 

  let lastVideoId = '';

  function handleNavigation() {
    const videoId = getCurrentVideoId();

    if (videoId && videoId !== lastVideoId) {
      lastVideoId = videoId;
      const onShorts = isShorts();
      // Shorts need extra time for their DOM to settle
      const delay = onShorts ? 1800 : 2000;
      console.log(`[SOMER YT] Navigation → ${onShorts ? 'Short' : 'Video'} ${videoId}`);
      setTimeout(processCurrentContent, delay);
    }

    if (!isContentPage() && lastVideoId) {
      lastVideoId = '';
      SOMER_SPIRAL.reset();
      SOMER_INJECTOR.resetSession();
    }
  }

  //  Init 

  function init() {
    document.querySelectorAll(`${SEL.homeFeedItem}, ${SEL.sidebarItem}`)
      .forEach(observeItem);
    mutationObserver.observe(document.body, { childList: true, subtree: true });
    setInterval(handleNavigation, 1500);

    // Score immediately if starting on a content page
    if (isContentPage()) {
      setTimeout(processCurrentContent, 3000);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg.type === 'SOMER_TOGGLE') settings.enabled = msg.payload.enabled;
    if (msg.type === 'SOMER_RESET_SESSION') {
      SOMER_SPIRAL.reset();
      SOMER_INJECTOR.resetSession();
    }
  });

})();
