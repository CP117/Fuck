
SCANNER_PRESETS = {
    "all": {"label": "All ranked", "directions": [], "tiers": [], "exclude_preview": False, "min_score": 0},
    "bullish": {"label": "Bullish focus", "directions": ["Bullish"], "tiers": [], "exclude_preview": False, "min_score": 0},
    "leaders": {"label": "Top leaders", "directions": ["Bullish"], "tiers": ["A", "B"], "exclude_preview": False, "min_score": 55},
    "value-safe": {"label": "Stable / quality", "directions": [], "tiers": ["A", "B", "C"], "exclude_preview": False, "min_score": 45},
    "degraded-view": {"label": "Fallback monitor", "directions": [], "tiers": [], "exclude_preview": False, "min_score": 0},
    "low-exit-risk": {"label": "Low exit risk", "directions": [], "tiers": ["A", "B", "C"], "exclude_preview": False, "min_score": 45, "max_exit_risk": 45, "exit_flags": ["hold"]},
    "reversal-watch": {"label": "Reversal watch", "directions": [], "tiers": [], "exclude_preview": False, "min_score": 0, "min_exit_risk": 60, "exit_flags": ["caution", "exit"]},
    "institutional-bullish": {"label": "Institutional bullish", "directions": [], "tiers": [], "exclude_preview": False, "min_score": 45, "min_institutional_confluence": 60, "institutional_bias_in": ["bullish"]},
    "options-bullish": {"label": "Options bullish", "directions": [], "tiers": [], "exclude_preview": False, "min_score": 45, "min_options_positioning": 60, "options_bias_in": ["bullish"]},
    "volume-confirmed": {"label": "Volume confirmed trend", "directions": [], "tiers": [], "exclude_preview": False, "min_score": 45, "trend_volume_delta_bucket_in": ["strong_bullish", "bullish", "strong_bearish", "bearish"]},
    "pin-risk": {"label": "Pin risk monitor", "directions": [], "tiers": [], "exclude_preview": False, "min_score": 0, "pin_risk_in": ["high", "moderate"]},
}


def resolve_filters(preset: str | None, direction: str | None = None, tier: str | None = None, min_score: float | None = None) -> dict:
    base = dict(SCANNER_PRESETS.get((preset or 'all').strip(), SCANNER_PRESETS['all']))
    base['preset'] = preset or 'all'
    if direction:
        base['directions'] = [direction]
    if tier:
        base['tiers'] = [tier]
    if min_score is not None:
        base['min_score'] = float(min_score)
    return base


def _fb(row: dict) -> dict:
    return row.get('factor_breakdown') or {}


def _market(row: dict) -> dict:
    return _fb(row).get('market') or {}


def _safe_num(value, default=0.0) -> float:
    try:
        return float(value)
    except Exception:
        return float(default)


def row_exit_score(row: dict) -> float:
    return _safe_num((((_fb(row).get('exit_model') or {}).get('score', 0)) or 0))


def row_exit_flag(row: dict) -> str:
    return (((_fb(row).get('exit_model') or {}).get('exit_flag')) or 'hold')


def row_trend_volume_delta_score(row: dict) -> float:
    return _safe_num(((_market(row).get('trend_volume_delta') or {}).get('score', 0)) or 0)


def row_trend_volume_delta_bucket(row: dict) -> str:
    return (((_market(row).get('trend_volume_delta') or {}).get('bucket')) or 'neutral')


def row_institutional_confluence_score(row: dict) -> float:
    return _safe_num(((_market(row).get('institutional_confluence') or {}).get('score', 0)) or 0)


def row_institutional_bias(row: dict) -> str:
    return (((_market(row).get('institutional_confluence') or {}).get('bias')) or 'neutral')


def row_options_positioning_score(row: dict) -> float:
    return _safe_num(((_market(row).get('options_positioning') or {}).get('score', 0)) or 0)


def row_options_bias(row: dict) -> str:
    return (((_market(row).get('options_positioning') or {}).get('bias')) or 'neutral')


def row_pin_risk(row: dict) -> str:
    return (((_market(row).get('options_positioning') or {}).get('pin_risk')) or 'low')


def row_options_gamma_level(row: dict) -> float:
    return _safe_num(((_market(row).get('options_positioning') or {}).get('gamma_level', 0)) or 0)


def row_iob_score(row: dict) -> float:
    return _safe_num(((_market(row).get('institutional_order_block') or {}).get('score', 0)) or 0)


def row_iob_state(row: dict) -> str:
    return (((_market(row).get('institutional_order_block') or {}).get('state')) or 'unknown')


def row_iob_bias(row: dict) -> str:
    return (((_market(row).get('institutional_order_block') or {}).get('bias')) or 'neutral')


def row_iob_distance_pct(row: dict) -> float:
    return _safe_num(((_market(row).get('institutional_order_block') or {}).get('distance_from_price_pct', 999)) or 999)


def row_iob_confidence(row: dict) -> float:
    return _safe_num(((_market(row).get('institutional_order_block') or {}).get('confidence', 0)) or 0)


def row_dark_pool_proxy_score(row: dict) -> float:
    return _safe_num(((_market(row).get('dark_pool_proxy') or {}).get('score', 0)) or 0)


def row_dark_pool_bias(row: dict) -> str:
    return (((_market(row).get('dark_pool_proxy') or {}).get('bias')) or 'neutral')


def row_dark_pool_distance_pct(row: dict) -> float:
    return _safe_num(((_market(row).get('dark_pool_proxy') or {}).get('distance_to_print_pct', 999)) or 999)


def row_dark_pool_memory_score(row: dict) -> float:
    return _safe_num(((_market(row).get('dark_pool_proxy') or {}).get('memory_reaction_score', 0)) or 0)


def row_dark_pool_pinning(row: dict) -> str:
    return (((_market(row).get('dark_pool_proxy') or {}).get('pinning_effect')) or 'low')


def row_factor_metric(row: dict, key: str):
    """Get a sortable metric value from a row.
    
    First tries scanner_metrics (which has all Phase 4b keys), then falls back
    to legacy factor_breakdown accessors, then final_score.
    """
    key = (key or '').strip()
    
    # Try scanner_metrics first (covers all Phase 4b keys)
    sm = row.get('scanner_metrics', {})
    if key in sm:
        val = sm[key]
        # Handle None/null values
        if val is None:
            return 0.0
        # Return numeric values directly
        if isinstance(val, (int, float)):
            return float(val)
        # For string values, return 0 (they shouldn't be sorted numerically)
        return 0.0
    
    # Legacy mapping for backward compatibility
    mapping = {
        'final_score': lambda r: _safe_num(r.get('final_score', 0)),
        'exit_risk': row_exit_score,
        'trend_volume_delta': row_trend_volume_delta_score,
        'institutional_confluence': row_institutional_confluence_score,
        'options_positioning': row_options_positioning_score,
        'institutional_order_block': row_iob_score,
        'dark_pool_proxy': row_dark_pool_proxy_score,
        'options_gamma_level': row_options_gamma_level,
    }
    fn = mapping.get(key)
    return fn(row) if fn else _safe_num(row.get('final_score', 0))


def sort_rows(rows: list[dict], sort_by: str | None = None, descending: bool = True) -> list[dict]:
    key = (sort_by or 'final_score').strip()
    return sorted(rows, key=lambda r: row_factor_metric(r, key), reverse=descending)


def apply_filters(rows: list[dict], filters: dict) -> list[dict]:
    out = []
    for row in rows:
        if filters.get('exclude_preview') and row.get('preview_only'):
            continue
        if filters.get('directions') and row.get('final_direction') not in filters['directions']:
            continue
        if filters.get('tiers') and row.get('tier') not in filters['tiers']:
            continue
        if _safe_num(row.get('final_score', 0)) < _safe_num(filters.get('min_score', 0)):
            continue
        if filters.get('max_exit_risk') is not None and row_exit_score(row) > _safe_num(filters.get('max_exit_risk')):
            continue
        if filters.get('min_exit_risk') is not None and row_exit_score(row) < _safe_num(filters.get('min_exit_risk')):
            continue
        if filters.get('exit_flags') and row_exit_flag(row) not in filters.get('exit_flags', []):
            continue
        if filters.get('min_institutional_confluence') is not None and row_institutional_confluence_score(row) < _safe_num(filters.get('min_institutional_confluence')):
            continue
        if filters.get('max_institutional_confluence') is not None and row_institutional_confluence_score(row) > _safe_num(filters.get('max_institutional_confluence')):
            continue
        if filters.get('institutional_bias_in') and row_institutional_bias(row) not in filters.get('institutional_bias_in', []):
            continue
        if filters.get('min_options_positioning') is not None and row_options_positioning_score(row) < _safe_num(filters.get('min_options_positioning')):
            continue
        if filters.get('max_options_positioning') is not None and row_options_positioning_score(row) > _safe_num(filters.get('max_options_positioning')):
            continue
        if filters.get('options_bias_in') and row_options_bias(row) not in filters.get('options_bias_in', []):
            continue
        if filters.get('trend_volume_delta_bucket_in') and row_trend_volume_delta_bucket(row) not in filters.get('trend_volume_delta_bucket_in', []):
            continue
        if filters.get('min_trend_volume_delta') is not None and row_trend_volume_delta_score(row) < _safe_num(filters.get('min_trend_volume_delta')):
            continue
        if filters.get('max_trend_volume_delta') is not None and row_trend_volume_delta_score(row) > _safe_num(filters.get('max_trend_volume_delta')):
            continue
        if filters.get('pin_risk_in') and row_pin_risk(row) not in filters.get('pin_risk_in', []):
            continue
        if filters.get('min_iob_score') is not None and row_iob_score(row) < _safe_num(filters.get('min_iob_score')):
            continue
        if filters.get('iob_state_in') and row_iob_state(row) not in filters.get('iob_state_in', []):
            continue
        if filters.get('iob_bias_in') and row_iob_bias(row) not in filters.get('iob_bias_in', []):
            continue
        if filters.get('max_iob_distance_pct') is not None and abs(row_iob_distance_pct(row)) > _safe_num(filters.get('max_iob_distance_pct')):
            continue
        if filters.get('min_iob_confidence') is not None and row_iob_confidence(row) < _safe_num(filters.get('min_iob_confidence')):
            continue
        if filters.get('min_dark_pool_proxy') is not None and row_dark_pool_proxy_score(row) < _safe_num(filters.get('min_dark_pool_proxy')):
            continue
        if filters.get('dark_pool_bias_in') and row_dark_pool_bias(row) not in filters.get('dark_pool_bias_in', []):
            continue
        if filters.get('max_print_distance_pct') is not None and abs(row_dark_pool_distance_pct(row)) > _safe_num(filters.get('max_print_distance_pct')):
            continue
        if filters.get('min_print_memory_score') is not None and row_dark_pool_memory_score(row) < _safe_num(filters.get('min_print_memory_score')):
            continue
        if filters.get('pinning_effect_in') and row_dark_pool_pinning(row) not in filters.get('pinning_effect_in', []):
            continue
        if filters.get('options_gamma_level_in'):
            gamma = (((row.get('factor_breakdown') or {}).get('market') or {}).get('options_positioning') or {}).get('gamma_level_label') or 'moderate'
            if gamma not in filters.get('options_gamma_level_in', []):
                continue
        if filters.get('dark_pool_attraction_state_in'):
            attraction = (((row.get('factor_breakdown') or {}).get('market') or {}).get('dark_pool_proxy') or {}).get('attraction_state') or 'neutral'
            if attraction not in filters.get('dark_pool_attraction_state_in', []):
                continue
        # ---- Phase 4b: registry-driven filters via scanner_metrics ----
        sm = row.get('scanner_metrics') or {}
        if filters.get('min_volume_sentiment_conviction') is not None and float(sm.get('volume_sentiment_conviction', 0) or 0) < float(filters['min_volume_sentiment_conviction']):
            continue
        if filters.get('volume_sentiment_bias_in') and sm.get('volume_sentiment_bias') not in filters['volume_sentiment_bias_in']:
            continue
        if filters.get('volume_sentiment_regime_in') and sm.get('volume_sentiment_regime') not in filters['volume_sentiment_regime_in']:
            continue
        if filters.get('effort_vs_result_in') and sm.get('effort_vs_result_label') not in filters['effort_vs_result_in']:
            continue
        if filters.get('reaction_classification_in') and sm.get('reaction_classification') not in filters['reaction_classification_in']:
            continue
        if filters.get('min_reaction_propel_probability') is not None and float(sm.get('reaction_propel_probability', 0) or 0) < float(filters['min_reaction_propel_probability']):
            continue
        if filters.get('min_reaction_reject_probability') is not None and float(sm.get('reaction_reject_probability', 0) or 0) < float(filters['min_reaction_reject_probability']):
            continue
        if filters.get('min_reaction_chop_probability') is not None and float(sm.get('reaction_chop_probability', 0) or 0) < float(filters['min_reaction_chop_probability']):
            continue
        if filters.get('dominant_zone_tier_in') and sm.get('dominant_zone_tier') not in filters['dominant_zone_tier_in']:
            continue
        if filters.get('max_dominant_zone_distance_pct') is not None and float(sm.get('dominant_zone_distance_pct', 99) or 99) > float(filters['max_dominant_zone_distance_pct']):
            continue
        if filters.get('min_dominant_zone_evidence') is not None and float(sm.get('dominant_zone_evidence', 0) or 0) < float(filters['min_dominant_zone_evidence']):
            continue
        if filters.get('iob_reaction_classification_in') and sm.get('iob_reaction_classification') not in filters['iob_reaction_classification_in']:
            continue
        if filters.get('min_iob_volume_alignment_score') is not None and float(sm.get('iob_volume_alignment_score', 50) or 50) < float(filters['min_iob_volume_alignment_score']):
            continue
        if filters.get('options_volume_alignment_in') and sm.get('options_volume_alignment') not in filters['options_volume_alignment_in']:
            continue
        out.append(row)
    return out
