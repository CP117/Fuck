// Headless harness: load app.js with DOM stubs and exercise the Phase 26.67
// experimental-composite engine on synthetic detail payloads.
const fs = require('fs');
const vm = require('vm');

const noop = () => {};
const elStub = { addEventListener: noop, classList: { toggle: noop, add: noop, remove: noop, contains: () => false }, querySelectorAll: () => [], querySelector: () => null, setAttribute: noop, getAttribute: () => null, scrollIntoView: noop, style: {}, innerHTML: '', textContent: '', hidden: false };
const docStub = {
  addEventListener: noop, querySelectorAll: () => [], querySelector: () => null,
  getElementById: () => null, createElement: () => ({ ...elStub }),
  body: { addEventListener: noop, appendChild: noop, removeChild: noop, contains: () => false, classList: { toggle: noop, add: noop, remove: noop } }, cookie: '',
  documentElement: { style: {}, classList: { toggle: noop } },
};
const sandbox = {
  document: docStub,
  window: { addEventListener: noop, matchMedia: () => ({ matches: false, addEventListener: noop }), location: { href: '', search: '' } },
  navigator: { userAgent: 'node' },
  localStorage: { getItem: () => null, setItem: noop, removeItem: noop },
  fetch: () => Promise.reject(new Error('no fetch')),
  console, Math, Date, JSON, setTimeout: noop, clearTimeout: noop, setInterval: noop, clearInterval: noop,
};
sandbox.globalThis = sandbox;
sandbox.window.localStorage = sandbox.localStorage;

let code = fs.readFileSync(process.argv[2] || '/app/frontend/app.js', 'utf8');
code += '\n;globalThis.__T = { _experimentalComposite, _EXP_TIMEFRAMES, renderExperimentalCompositeCard, _rowConsensusStrip, _rowConsensusCounts, passesConsensusFilter, _ffDirVote, state };\n';
vm.createContext(sandbox);
vm.runInContext(code, sandbox, { filename: 'app.js' });

const T = sandbox.__T;
T.state.futureHorizon = '1h_hold';

function mkDetail(driftSign) {
  const s = driftSign;
  return {
    symbol: 'TEST',
    forward_metrics_garch: {
      forward_1d: { drift_pct: 0.8 * s, sigma_pct: 2.0, direction_cf: s > 0 ? 'Bullish' : 'Bearish', p_up_cf: s > 0 ? 0.63 : 0.37, jump_drift_pct: 0.05 * s, effective_kelly_rank: 0.01 * s, directional_certainty_cf: 0.35, lab_qi_certainty: 0.55 },
      forward_overnight: { p_up_cf: s > 0 ? 0.58 : 0.42, drift_pct: 0.4 * s, sigma_pct: 1.3 },
    },
    forward_metrics: { forward_1d: { drift_pct: 0.8 * s, sigma_pct: 2.0 } },
    lab_signals: { ssa_trend_slope_pct_per_day: 0.2 * s, rsv_upside_share: s > 0 ? 0.6 : 0.4, egarch_leverage_gamma: -0.05, vol_hmm_p_stressed: 0.3, permutation_entropy: 0.9 },
    strategy_signals: { emd_imf1_slope_pct_per_day: 0.1 * s, ar1_coefficient: 0.05 * s, vol_regime_momentum: 0.2, rqa_determinism_pct: 0.45 },
    predictive_expansion_signals: { msm_drift_premium: 0.3 * s, trend_curvature_pct: 0.01 * s, multiscale_consistency: 0.5 * s, ml_residual_edge: 0.4 * s, drawdown_memory_score: 0.1 * s, ts_nonlinear_dependence: 0.6, lead_lag_influence: 0.5, liq_adjusted_signal: 0.7, entropy_regime_stability: 0.6, volofvol_regime_score: 0.4, local_causal_cone_signal: 0.2 * s, quantum_path_interference_index: 0.1 * s, local_lyapunov_volatility_exponent: 0.3, temporal_renormalization_score: 0.5 },
  };
}

console.log('=== BULLISH stock (positive drift) ===');
const bull = mkDetail(1);
T._EXP_TIMEFRAMES.forEach((tf) => {
  const r = T._experimentalComposite(bull, tf);
  console.log(`  ${tf.label.padEnd(10)} -> ${r.dir.padEnd(7)} conf=${r.confidence}%  score=${r.score.toFixed(3)}  signals=${r.n} (${r.up}up/${r.down}dn) basePUp=${(r.basePUp*100).toFixed(1)}%`);
});

console.log('=== BEARISH stock (negative drift) ===');
const bear = mkDetail(-1);
T._EXP_TIMEFRAMES.forEach((tf) => {
  const r = T._experimentalComposite(bear, tf);
  console.log(`  ${tf.label.padEnd(10)} -> ${r.dir.padEnd(7)} conf=${r.confidence}%  score=${r.score.toFixed(3)}`);
});

// Sanity assertions
const bw = T._EXP_TIMEFRAMES.map((tf) => T._experimentalComposite(bull, tf));
const allUp = bw.every((r) => r.dir === 'Up');
const monotone = bw.find(r=>r.tf.key==='month').confidence >= bw.find(r=>r.tf.key==='15m').confidence;
console.log('ASSERT allUp(bullish):', allUp);
console.log('ASSERT month_conf>=15m_conf:', monotone);
const card = T.renderExperimentalCompositeCard(bull);
console.log('ASSERT card renders 7 buttons:', (card.match(/exp-tf-btn/g)||[]).length === 7);
const strip = T._rowConsensusStrip(bull);
console.log('ASSERT row strip has 7 cells:', (strip.match(/cs-cell/g)||[]).length === 7);
console.log('ASSERT row strip cached:', T._rowConsensusStrip(bull) === strip);
console.log('ASSERT empty row strip dash:', T._rowConsensusStrip({symbol:'X'}).includes('cs-empty'));
// Consensus counts + filter
const cnt = T._rowConsensusCounts(bull);
console.log('ASSERT bullish net>0:', cnt.net > 0, '(up=' + cnt.up + ' down=' + cnt.down + ')');
T.state.consensusFilter = 'up6';
console.log('ASSERT up6 passes bullish:', T.passesConsensusFilter(bull) === true);
console.log('ASSERT up6 rejects bearish:', T.passesConsensusFilter(bear) === false);
T.state.consensusFilter = 'down7';
console.log('ASSERT down7 passes bearish:', T.passesConsensusFilter(bear) === true);
T.state.consensusFilter = 'all';
