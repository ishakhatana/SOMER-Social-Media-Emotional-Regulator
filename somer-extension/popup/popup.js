/**
 * SOMER — Popup Script
 * Renders session stats, ELS meter, mood meter, and settings.
 */

(async function () {
  'use strict';

  //  Fetch stats from background 
  const data = await new Promise(resolve => {
    chrome.runtime.sendMessage({ type: 'SOMER_GET_STATS' }, resolve);
  });

  const sessionStats  = data?.somer_session_stats || null;
  const settings      = await getSettings();

  //  Render session stats 
  if (sessionStats) {
    setText('stat-avg-els',       sessionStats.avgEls?.toFixed(0) ?? '—');
    setText('stat-posts',         sessionStats.totalPostsScored ?? '—');
    setText('stat-interventions', sessionStats.interventionCount ?? '—');
    setText('stat-spiral',        formatSpiral(sessionStats.spiralState));

    // ELS bar — invert: the bar shows how much is NOT filled (green = calm)
    const els  = sessionStats.avgEls || 0;
    const fill = Math.max(0, 100 - els); // right side mask
    const barFill = document.getElementById('els-bar-fill');
    if (barFill) barFill.style.left = `${els}%`;  // expose left portion

    // Level badge
    const level = elsToLevel(els);
    const badge = document.getElementById('els-level-badge');
    if (badge) {
      badge.textContent = level;
      badge.className   = `els-badge els-badge--${level.toLowerCase()}`;
    }

    // Status banner
    updateStatusBanner(sessionStats.spiralState, settings.enabled);
  } else {
    setText('stat-avg-els',       '—');
    setText('stat-posts',         '0');
    setText('stat-interventions', '0');
    setText('stat-spiral',        'NONE');
    updateStatusBanner('NONE', settings.enabled);
  }

  //  Apply settings to UI 
  const toggleEnabled = document.getElementById('toggle-enabled');
  const settingAge    = document.getElementById('setting-age');
  const settingNudges = document.getElementById('setting-nudges');

  if (toggleEnabled) toggleEnabled.checked = settings.enabled !== false;
  if (settingAge    && settings.ageGroup) settingAge.value = settings.ageGroup;
  if (settingNudges)  settingNudges.checked = settings.showNudges !== false;

  //  Toggle SOMER on/off 
  toggleEnabled?.addEventListener('change', async () => {
    const enabled = toggleEnabled.checked;
    await saveSettings({ enabled });
    chrome.runtime.sendMessage({ type: 'SOMER_TOGGLE', payload: { enabled } });
    updateStatusBanner(sessionStats?.spiralState || 'NONE', enabled);
  });

  //  Age group 
  settingAge?.addEventListener('change', () => {
    saveSettings({ ageGroup: settingAge.value });
  });

  //  Nudges toggle 
  settingNudges?.addEventListener('change', () => {
    saveSettings({ showNudges: settingNudges.checked });
  });

  //  Mood Meter 
  document.querySelectorAll('.mood__btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.mood__btn').forEach(b => b.classList.remove('mood__btn--selected'));
      btn.classList.add('mood__btn--selected');
      const score = parseInt(btn.dataset.score);
      saveMoodEntry(score);
      const response = document.getElementById('mood-response');
      if (response) {
        const messages = {
          1: 'Sorry you\'re feeling low. Take a break if you can =',
          2: 'Hang in there. SOMER\'s got your back.',
          3: 'Thanks for checking in. Staying balanced! ',
          4: 'Good to hear! Keep that energy ',
          5: 'Amazing! Have a great scroll ',
        };
        response.textContent = messages[score] || 'Thanks!';
      }
    });
  });

  //  Reset Session 
  document.getElementById('btn-reset')?.addEventListener('click', () => {
    chrome.runtime.sendMessage({ type: 'SOMER_RESET_SESSION' });
    chrome.runtime.sendMessage({ type: 'SOMER_RESET_BADGE' });
    // Reset UI
    ['stat-avg-els','stat-posts','stat-interventions'].forEach(id => setText(id, '0'));
    setText('stat-spiral', 'NONE');
    const barFill = document.getElementById('els-bar-fill');
    if (barFill) barFill.style.left = '0%';
    const badge = document.getElementById('els-level-badge');
    if (badge) { badge.textContent = 'CALM'; badge.className = 'els-badge els-badge--calm'; }
  });

  //  Feedback link 
  document.getElementById('btn-feedback')?.addEventListener('click', () => {
    chrome.tabs.create({ url: 'https://somer.ai/feedback' });
  });

  //  Helpers 

  function setText(id, value) {
    const el = document.getElementById(id);
    if (el) el.textContent = value;
  }

  function elsToLevel(els) {
    if (els <= 40) return 'CALM';
    if (els <= 65) return 'ELEVATED';
    if (els <= 80) return 'HIGH';
    return 'CRITICAL';
  }

  function formatSpiral(state) {
    const labels = { NONE: 'None', BUILDING: 'Building', ACTIVE: 'Active', RESOLVED: 'Resolved' };
    return labels[state] || state || '—';
  }

  function updateStatusBanner(spiralState, enabled) {
    const dot  = document.getElementById('status-dot');
    const text = document.getElementById('status-text');
    if (!dot || !text) return;

    if (!enabled) {
      dot.className  = 'status__dot status__dot--off';
      text.textContent = 'SOMER is paused';
      return;
    }
    switch (spiralState) {
      case 'ACTIVE':
        dot.className    = 'status__dot status__dot--warn';
        text.textContent = ' Spiral detected — rebalancing feed';
        break;
      case 'CRITICAL':
        dot.className    = 'status__dot status__dot--crit';
        text.textContent = ' Critical content detected';
        break;
      case 'BUILDING':
        dot.className    = 'status__dot status__dot--warn';
        text.textContent = 'Emotional load building…';
        break;
      case 'RESOLVED':
        dot.className    = 'status__dot';
        text.textContent = ' Feed rebalanced — feeling better?';
        break;
      default:
        dot.className    = 'status__dot';
        text.textContent = 'Monitoring your feed';
    }
  }

  async function getSettings() {
    return new Promise(resolve => {
      chrome.storage.local.get(['somer_settings'], data => {
        resolve(data?.somer_settings || { enabled: true, ageGroup: 'teen', showNudges: true });
      });
    });
  }

  async function saveSettings(partial) {
    const current = await getSettings();
    const updated = { ...current, ...partial };
    chrome.storage.local.set({ somer_settings: updated });
  }

  function saveMoodEntry(score) {
    chrome.storage.local.get(['somer_mood_log'], data => {
      const log = data.somer_mood_log || [];
      log.push({ score, ts: Date.now() });
      chrome.storage.local.set({ somer_mood_log: log.slice(-90) }); // 90-entry rolling log
    });
  }

})();
