/**
 * SOMER — Spiral Detector (Browser)
 * Stateful session-level negativity spiral tracker.
 *
 * State machine:
 *   NONE → BUILDING (1-2 consecutive HIGH/CRITICAL)
 *        → ACTIVE   (3rd consecutive HIGH/CRITICAL, or any single CRITICAL)
 *        → RESOLVED (2 consecutive CALM posts)
 *        → NONE     (3 consecutive CALM or manual reset)
 *
 * All state is kept in memory per page session.
 * Persisted to chrome.storage.local for popup stats.
 */

const SOMER_SPIRAL = (() => {

  //  Config 
  const CONFIG = {
    SPIRAL_TRIGGER_CONSECUTIVE: 3,
    SINGLE_CRITICAL_TRIGGERS:   true,
    SPIRAL_RESOLVE_CONSECUTIVE: 2,
    INTERVENTION_COOLDOWN:      5,   // posts between interventions
    ROLLING_WINDOW:             10,
    HIGH_LEVELS:                ['HIGH', 'CRITICAL'],
    CALM_LEVEL:                 'CALM',
  };

  //  Session State 
  let state = {
    spiralState:            'NONE',   // NONE | BUILDING | ACTIVE | RESOLVED
    consecutiveHigh:        0,
    consecutiveCalm:        0,
    totalPostsScored:       0,
    interventionCount:      0,
    postsSinceIntervention: 0,
    elsHistory:             [],       // rolling window
    platform:               'unknown',
    sessionStart:           Date.now(),
  };

  //  State Machine 

  function transition(elsScore) {
    const isHigh     = CONFIG.HIGH_LEVELS.includes(elsScore.level);
    const isCritical = elsScore.level === 'CRITICAL';
    const isCalm     = elsScore.level === CONFIG.CALM_LEVEL;

    switch (state.spiralState) {
      case 'NONE':
        if (isCritical && CONFIG.SINGLE_CRITICAL_TRIGGERS) {
          state.spiralState    = 'ACTIVE';
          state.consecutiveHigh = 1;
          state.consecutiveCalm = 0;
        } else if (isHigh) {
          state.consecutiveHigh++;
          state.consecutiveCalm = 0;
          state.spiralState = state.consecutiveHigh >= CONFIG.SPIRAL_TRIGGER_CONSECUTIVE
            ? 'ACTIVE' : 'BUILDING';
        } else {
          state.consecutiveHigh = 0;
        }
        break;

      case 'BUILDING':
        if (isCritical && CONFIG.SINGLE_CRITICAL_TRIGGERS) {
          state.spiralState    = 'ACTIVE';
          state.consecutiveCalm = 0;
        } else if (isHigh) {
          state.consecutiveHigh++;
          state.consecutiveCalm = 0;
          if (state.consecutiveHigh >= CONFIG.SPIRAL_TRIGGER_CONSECUTIVE) {
            state.spiralState = 'ACTIVE';
          }
        } else {
          // Any calm post breaks a building spiral
          state.consecutiveHigh = 0;
          state.consecutiveCalm++;
          state.spiralState = 'NONE';
        }
        break;

      case 'ACTIVE':
        if (isCalm) {
          state.consecutiveCalm++;
          state.consecutiveHigh = 0;
          if (state.consecutiveCalm >= CONFIG.SPIRAL_RESOLVE_CONSECUTIVE) {
            state.spiralState = 'RESOLVED';
          }
        } else if (isHigh) {
          state.consecutiveHigh++;
          state.consecutiveCalm = 0;
        }
        break;

      case 'RESOLVED':
        if (isHigh) {
          state.consecutiveHigh = 1;
          state.consecutiveCalm = 0;
          state.spiralState = 'BUILDING';
        } else if (isCalm) {
          state.consecutiveCalm++;
          if (state.consecutiveCalm >= 3) state.spiralState = 'NONE';
        }
        break;
    }
  }

  function recommendIntervention(elsScore) {
    const cooldownActive = (
      state.postsSinceIntervention < CONFIG.INTERVENTION_COOLDOWN
      && state.interventionCount > 0
    );

    // Critical always fires regardless of cooldown
    if (elsScore.level === 'CRITICAL') return 'HARD_STOP';
    if (cooldownActive) return 'NONE';

    if (state.spiralState === 'ACTIVE') return 'BALANCE_INJECT';
    if (state.spiralState === 'BUILDING' && state.consecutiveHigh >= 2) return 'BALANCE_INJECT';

    const avg = rollingAvg();
    if (elsScore.level === 'ELEVATED' && avg > 55) return 'SOFT_NUDGE';

    return 'NONE';
  }

  //  Public API 

  /**
   * Process a new ELS score through the state machine.
   * @param {ELSScore} elsScore
   * @returns {{ state: SessionState, intervention: string }}
   */
  function process(elsScore) {
    state.totalPostsScored++;
    state.postsSinceIntervention++;

    // Rolling window
    state.elsHistory.push(elsScore.rawScore);
    if (state.elsHistory.length > CONFIG.ROLLING_WINDOW) {
      state.elsHistory.shift();
    }

    const prevSpiral = state.spiralState;
    transition(elsScore);
    const intervention = recommendIntervention(elsScore);

    if (intervention !== 'NONE') {
      state.interventionCount++;
      state.postsSinceIntervention = 0;
    }

    if (state.spiralState !== prevSpiral) {
      console.log(`[SOMER Spiral] ${prevSpiral} → ${state.spiralState} | ELS: ${elsScore.rawScore}`);
    }

    // Persist stats to storage for popup
    persistStats();

    return {
      spiralState:   state.spiralState,
      intervention,
      sessionStats:  getStats(),
    };
  }

  function reset() {
    state = {
      spiralState:            'NONE',
      consecutiveHigh:        0,
      consecutiveCalm:        0,
      totalPostsScored:       0,
      interventionCount:      0,
      postsSinceIntervention: 0,
      elsHistory:             [],
      platform:               state.platform,
      sessionStart:           Date.now(),
    };
    persistStats();
  }

  function setPlatform(platform) {
    state.platform = platform;
  }

  function getStats() {
    return {
      spiralState:       state.spiralState,
      totalPostsScored:  state.totalPostsScored,
      interventionCount: state.interventionCount,
      avgEls:            rollingAvg(),
      consecutiveHigh:   state.consecutiveHigh,
      platform:          state.platform,
      sessionDuration:   Math.round((Date.now() - state.sessionStart) / 1000),
    };
  }

  function rollingAvg() {
    if (state.elsHistory.length === 0) return 0;
    const sum = state.elsHistory.reduce((a, b) => a + b, 0);
    return Math.round((sum / state.elsHistory.length) * 100) / 100;
  }

  function persistStats() {
    if (typeof chrome !== 'undefined' && chrome.storage) {
      chrome.storage.local.set({ somer_session_stats: getStats() });
    }
  }

  return { process, reset, setPlatform, getStats };

})();

window.SOMER_SPIRAL = SOMER_SPIRAL;
