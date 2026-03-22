# DOM Selector Update Guide

Instagram and YouTube change their internal CSS class names regularly.
When SOMER stops detecting posts, the selectors need updating.
This guide explains what to update and how to find the new selectors.

---

## How to Know Selectors Are Broken

Open DevTools Console on YouTube or Instagram.
If selectors are working, you see:
```
[SOMER YT] yt_abc123 (feed) | ELS: 18.2 (CALM) | "cooking tutorial..."
```

If selectors are broken, you see nothing in the console after the init message,
even though you are scrolling through posts.

---

## Instagram Selectors

File: `somer-extension/content/instagram.js`

The selector configuration is at the top of the file in the `SEL` object:

```javascript
const SEL = {
  feedContainer: 'main[role="main"]',
  post:          'article[role="presentation"]',
  caption:       '._a9zs, h1, span[class*="x193iq5w"]',
  altText:       'img[alt]:not([alt=""])',
};
```

### How to find the correct caption selector

1. Open Instagram in Chrome
2. Open DevTools (Cmd+Option+J)
3. Click the element picker (cursor icon top-left of DevTools)
4. Click on a post caption
5. In the Elements panel, look at the highlighted element
6. Copy its class name or attribute

Example: if the caption element shows `<span class="_a9zs _abc12">text</span>`,
the selector is `._a9zs` (the first class).

### Stability of Instagram selectors

| Selector              | Stability | Notes                                    |
|-----------------------|-----------|------------------------------------------|
| article[role="..."]   | High      | ARIA attributes rarely change            |
| main[role="main"]     | High      | Semantic HTML                            |
| ._a9zs                | Medium    | Obfuscated class, changes every few months |
| span[class*="x193"]   | Low       | Internal class, changes frequently      |
| img[alt]:not([alt=""]) | High     | Standard HTML attribute                 |

### Fallback chain

The caption selector in instagram.js uses a comma-separated list as fallback:
```javascript
caption: '._a9zs, h1, span[class*="x193iq5w"]'
```

This tries each selector in order. If `._a9zs` stops working, `h1` is tried next.
Update the first selector in the list when Instagram changes their classes.

---

## YouTube Selectors

File: `somer-extension/content/youtube.js`

```javascript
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
```

### Stability of YouTube selectors

| Selector                    | Stability | Notes                                  |
|-----------------------------|-----------|----------------------------------------|
| ytd-rich-item-renderer      | Very High | Custom element names rarely change     |
| ytd-compact-video-renderer  | Very High | Custom element names rarely change     |
| #video-title                | High      | Stable ID attribute                    |
| #channel-name               | High      | Stable ID attribute                    |
| .ytp-title-link             | High      | Player class, stable                   |
| .captions-text span         | Medium    | CSS class, may change                  |

YouTube's `ytd-*` custom element selectors are by far the most stable.
They are part of YouTube's Polymer-based component system and have not changed
since the site's redesign. Focus updates on the CSS class-based selectors.

---

## Shorts Selectors

YouTube Shorts use a different DOM than regular videos.
Selectors are in the `extractShortsText()` function in `youtube.js`:

```javascript
const titleCandidates = [
  'ytd-reel-video-renderer #title',
  'ytd-shorts #title',
  'h2.title',
  '#shorts-container h2',
];
```

Shorts DOM changes more frequently than regular YouTube.
If Shorts stop being scored, update these selectors first.

---

## Testing Updated Selectors

After editing selectors, test them in the DevTools console before reloading:

```javascript
// Test Instagram caption selector
document.querySelectorAll('._a9zs').length
// Should return a positive number if posts are visible

// Test YouTube feed item selector
document.querySelectorAll('ytd-rich-item-renderer').length
// Should return the number of visible video cards
```

---

## Reporting Selector Issues

When creating a bug report for broken selectors, include:

1. Platform (YouTube / Instagram / Instagram Reels / YouTube Shorts)
2. What you see in the console (screenshot)
3. The current selector value (from the SEL object)
4. The new selector you found (from DevTools Elements panel)
5. The date (platforms change selectors in waves during deployments)
