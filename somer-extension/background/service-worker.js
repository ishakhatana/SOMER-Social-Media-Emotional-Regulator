/**
 * SOMER — Service Worker (Manifest V3 Background)
 * Handles:
 *   - Extension badge (intervention count)
 *   - Cross-tab message routing
 *   - Daily session stats aggregation
 *   - Alarm-based stats persistence
 */

//  Badge management 
let interventionCount = 0;

function updateBadge(count) {
  chrome.action.setBadgeText({ text: count > 0 ? String(count) : '' });
  chrome.action.setBadgeBackgroundColor({ color: '#1A6B8A' });
}

//  Message handler 
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {

  if (msg.type === 'SOMER_INTERVENTION') {
    interventionCount++;
    updateBadge(interventionCount);

    // Aggregate daily stats
    chrome.storage.local.get(['somer_daily_stats'], (data) => {
      const today = new Date().toISOString().slice(0, 10);
      const stats = data.somer_daily_stats || {};

      if (!stats[today]) {
        stats[today] = { interventions: 0, platforms: {}, sessions: 0 };
      }
      stats[today].interventions++;

      const platform = msg.payload.platform || 'unknown';
      stats[today].platforms[platform] = (stats[today].platforms[platform] || 0) + 1;

      // Keep only last 30 days
      const keys = Object.keys(stats).sort();
      if (keys.length > 30) delete stats[keys[0]];

      chrome.storage.local.set({ somer_daily_stats: stats });
    });
    return true;
  }

  if (msg.type === 'SOMER_GET_STATS') {
    chrome.storage.local.get(
      ['somer_session_stats', 'somer_daily_stats', 'somer_feedback', 'somer_injections'],
      (data) => sendResponse(data)
    );
    return true; // async response
  }

  if (msg.type === 'SOMER_RESET_BADGE') {
    interventionCount = 0;
    updateBadge(0);
    return;
  }

  // Relay toggle/reset to all active SOMER tabs
  if (msg.type === 'SOMER_TOGGLE' || msg.type === 'SOMER_RESET_SESSION') {
    chrome.tabs.query({ url: ['https://www.instagram.com/*', 'https://www.youtube.com/*'] }, (tabs) => {
      tabs.forEach(tab => {
        chrome.tabs.sendMessage(tab.id, msg).catch(() => {}); // tab may not have content script
      });
    });
    return;
  }
});

//  On install: set defaults 
chrome.runtime.onInstalled.addListener(({ reason }) => {
  if (reason === 'install') {
    chrome.storage.local.set({
      somer_settings: {
        enabled:   true,
        ageGroup:  'teen',
        language:  'en',
        showNudges: true,
      },
      somer_daily_stats:   {},
      somer_feedback:      [],
      somer_injections:    [],
    });
    console.log('[SOMER] Extension installed. Defaults set.');
  }
});

//  Daily reset alarm 
chrome.alarms.create('somer_daily_reset', { periodInMinutes: 1440 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === 'somer_daily_reset') {
    interventionCount = 0;
    updateBadge(0);
    console.log('[SOMER] Daily badge reset.');
  }
});
