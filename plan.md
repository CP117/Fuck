# plan.md — Phase 26.60+ Predictive Expansion (Spec PDF)

## 1) Objectives
- Integrate **10 standard metrics** + **4 reality_breaker overlays** using **exact field names/semantics** from the PDF; **do not modify** existing metrics.
- Add **5 composite multipliers** with strict **clamps**, **soft-fail** behavior, and transparent formulas:
  - `strategy_v2_rank_multiplier` (0.6–1.4)
  - `regime_risk_multiplier` (0.6–1.4)
  - `ml_rank_multiplier` (0.8–1.2)
  - `liqKellyFactor` (0.7–1.3)
  - `reality_breaker_multiplier` (0.5–1.5, **Advanced Experimental Mode only**)
- Integrate toggles + cascade semantics (parent + blend) for Strategy V2, Regime Risk, ML Overlay; keep all reality_breaker toggles **default OFF**.
- Update ranking pipeline to:
  - `effective_kelly_rank_final = effective_kelly_rank × lab × strategy × strategy_v2 × regime_risk × liqKellyFactor × ml_rank_multiplier (× reality_breaker_multiplier when enabled)`
- Add UI/popup registry metadata for all new metrics (labels/units/range/tone/intensity/purpose) consistent with existing chip rules.
- Ship a fresh **Leveraged ZIP** and ensure `/api/download/leveraged` serves it.

---

## 2) Implementation Steps

### Phase 1 — Core POC (Isolation; must pass before full app wiring)
**Core workflow to prove:** new metrics → composite multipliers → ranking blend toggles → persistence → UI display (no breakage).

User stories:
1. As a user, I can enable Strategy V2 and see its metrics computed for a symbol without changing existing columns.
2. As a user, I can toggle “Blend Strategy V2 into ranking” and see rank ordering change predictably and reversibly.
3. As a user, missing data (no drivers, short history) yields neutral multipliers and no crashes.
4. As a user, I can keep reality_breaker disabled and confirm ranks are unchanged vs baseline.
5. As a user, I can enable Advanced Experimental Mode and see reality_breaker fields appear with warning badges and hard clamps.

Steps:
- Websearch best-practice references for: Markov-switching drift, nonlinear dependence scoring, entropy stability, liquidity scaling, lightweight ML residual edge.
- Create a standalone **Python POC script** (in `scripts/` or `tools/`) that:
  - Loads sample cached close histories + a few snapshot rows.
  - Computes all 10 standard metrics + the 3 standard multipliers + `liqKellyFactor`.
  - Verifies clamp ranges + soft-fail paths.
  - Prints a before/after effective rank showing blend impact.
- Add minimal pytest POC tests validating:
  - Clamp ranges; missing dependencies → neutral.
  - Ranking formula multiplication ordering.

### Phase 2 — V1 App Development (wire proven POC into production pipeline)
User stories:
1. As a user, I can see new metric values in the symbol detail panel with consistent tone/intensity.
2. As a user, I can enable parent toggles and view metrics even when not blended.
3. As a user, I can enable blend toggles and the leaderboard ranking updates without breaking filters/pagination.
4. As a user, I can see composite multipliers (Strategy V2 / Regime Risk / ML / Liquidity) and understand what drives them.
5. As a user, I can download the new Leveraged ZIP and run it locally with no extra installs.

Backend:
- Add compute module(s) (e.g., `app/services/predictive_expansion.py`) implementing the **10 standard metric keys**:
  - `msm_drift_premium`, `ts_nonlinear_dependence`, `trend_curvature_pct`, `lead_lag_influence`, `volofvol_regime_score`,
    `multiscale_consistency`, `entropy_regime_stability`, `drawdown_memory_score`, `liq_adjusted_signal`, `ml_residual_edge`.
- Add advanced overlay module (e.g., `app/services/reality_breaker_overlays.py`) implementing the **4 reality_breaker keys**:
  - `local_causal_cone_signal`, `quantum_path_interference_index`, `local_lyapunov_volatility_exponent`, `temporal_renormalization_score`.
- Add composite multiplier computation:
  - `strategy_v2_rank_multiplier`, `regime_risk_multiplier`, `ml_rank_multiplier`, `liqKellyFactor`, `reality_breaker_multiplier`.
- Inject new fields into existing per-symbol payloads **without renaming/removing** existing ones (ensure `snapshot_store` merge preserves these new blocks).
- Update ranking computation (likely in `scoring_service.py` / future metrics assembly) to multiply in new factors only when toggles are active.
- Add telemetry endpoints/fields:
  - show active toggles, multiplier components, clamp hits, missing-dependency counts.

Frontend (Vanilla JS):
- Add toggles:
  - Parent: `Strategy V2`, `Regime Risk`, `ML Overlay`, plus **Advanced Experimental Mode**.
  - Blend: `Blend Strategy V2 into ranking`, `Blend Regime Risk into ranking`, `Blend ML into ranking`.
  - Reality breaker: per-overlay toggles + optional `Blend reality_breaker into ranking` (all **default OFF**).
- Implement cascade semantics:
  - Enabling a blend auto-enables parent + Future Mode.
  - Disabling parent auto-disables its blend.
  - Metrics remain viewable even when not blended.
- Add detail-panel sections + popovers for all new metrics and 5 multipliers.
- Ensure tone/intensity is consistent with existing chip semantics; add registry metadata entries for new keys.

Testing checkpoint:
- Run full `pytest tests/`.
- Manual curl verification for snapshot endpoints and toggle persistence.

### Phase 3 — Feature Expansion + Hardening
User stories:
1. As a user, I can see why a multiplier is neutral (missing deps) directly in the UI.
2. As a user, I can confirm “no reality_breaker impact” when Advanced Experimental Mode is OFF.
3. As a user, enabling reality_breaker shows explicit warning badges and never silently flips direction.
4. As a user, I can export/download a ZIP artifact after changes.
5. As a user, the dashboard stays responsive (no long task lockups) while extra metrics compute.

Steps:
- Implement richer missing-data diagnostics + UI badges.
- Add strict safeguards for reality_breaker overlays:
  - hard clamps per component, degrade-to-neutral, heavy logging, telemetry when rank materially changes.
  - prevent direction flips unless explicit override toggle exists.
- Add performance controls (sampling, caching) for heavy metrics.
- Add regression tests:
  - toggle cascade behavior, rank stability when OFF, clamp invariants, UI JSON schema compatibility.

### Phase 4 — Final Validation + Packaging
User stories:
1. As a user, I can upgrade by downloading the new Leveraged ZIP from `/api/download/leveraged`.
2. As a user, the ZIP runs locally with the same commands as before.
3. As a user, existing metrics behave exactly as before when new toggles are OFF.
4. As a user, enabling each blend produces measurable but bounded rank changes.
5. As a user, reality_breaker overlays remain opt-in and visibly labeled.

Steps:
- Run full test suite + targeted curl flows.
- Build artifact: `bash /app/scripts/build_zip_leveraged.sh`.
- Verify `/api/download/leveraged` serves the new ZIP.

---

## 3) Next Actions (immediate)
1. Add POC script + minimal tests for computing the 10 metrics + 4 multipliers + rank blending.
2. Implement metric registry entries for all new keys (labels/units/range/role).
3. Wire Strategy V2 / Regime Risk / ML toggles into ranking (keep defaults OFF).
4. Add Advanced Experimental Mode scaffolding + reality_breaker stubs (return neutral) to prove gating.
5. Once POC passes, implement full computations + UI sections, then rebuild Leveraged ZIP.

---

## 4) Success Criteria
- All 14 new metric keys exist in outputs with correct semantics; existing metrics unchanged.
- Multipliers respect clamp ranges and soft-fail to neutral when inputs missing.
- Toggle cascade works exactly; all reality_breaker overlays are behind toggles and default OFF.
- Ranking pipeline matches the specified multiplication order; OFF toggles yield baseline ranks.
- UI shows new sections + popovers with consistent tone/intensity; experimental overlays clearly labeled.
- Full `pytest` passes; ZIP rebuild succeeds; fresh download link works: `GET /api/download/leveraged`.
