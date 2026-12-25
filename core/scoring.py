from typing import Any, Dict

STATUS_VALUE = {
    "ok": 1.0,
    "risk": 0.4,
    "challenge": 0.25,
    "blocked": 0.0,
    "error": 0.0,
    "skip": 0.0,
}


def compute_score(row: Dict[str, Any], options: Dict[str, Any]) -> float:
    """Weighted 0..100 score normalized dynamically across enabled checks."""
    if not row.get("alive"):
        return 0.0

    weights = []
    # AI unlock (40)
    enabled_ai = [k for k in ("gemini", "openai", "claude", "ms_copilot", "gh_copilot") if options.get("checks", {}).get(k, True)]
    if enabled_ai:
        ai_map = row.get("ai") or {}
        pts = sum(STATUS_VALUE.get((ai_map.get(k) or {}).get("status", "error"), 0.0) for k in enabled_ai) / len(enabled_ai)
        weights.append((40.0, pts))

    # Stability / low packet loss (25)
    loss_pct = row.get("loss_pct")
    if loss_pct is not None:
        stab_pts = max(0.0, 1.0 - float(loss_pct) / 100.0)
        jitter = row.get("jitter_ms")
        if jitter is not None:
            stab_pts *= max(0.6, 1.0 - min(400.0, float(jitter)) / 1000.0)
        weights.append((25.0, stab_pts))

    # Download speed (20) — 4 MB/s (~32 Mbps) gives full points
    down_mbs = row.get("down_mbs")
    if down_mbs is not None and row.get("speed_tested"):
        spd_pts = min(1.0, float(down_mbs) / 4.0)
        weights.append((20.0, spd_pts))

    # Latency P50/P95 (15) — <= 120ms full, >= 1200ms zero
    lat = row.get("p50_ms") if row.get("p50_ms") is not None else row.get("init_rtt_ms")
    if lat is not None:
        lat_pts = max(0.0, min(1.0, (1200.0 - float(lat)) / 1080.0))
        weights.append((15.0, lat_pts))

    if not weights:
        return 0.0
    total_w = sum(w for w, _ in weights)
    score = sum(w * v for w, v in weights) / total_w * 100.0
    return round(score, 1)


def count_ai_ok(row: Dict[str, Any]) -> int:
    ai = row.get("ai") or {}
    return sum(1 for v in ai.values() if v.get("status") == "ok")
