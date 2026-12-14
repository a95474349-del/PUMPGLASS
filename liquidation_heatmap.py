"""
Liquidation Heatmap Estimator
Estima niveles de precio con alta concentración de liquidaciones
basándose en swing points agrupados (clusters).

Lógica PumpGlass Pro:
- Los precios con múltiples toques (swing highs/lows) acumulan stops y liquidaciones.
- El precio tiende a ser "atraído" hacia esos niveles.
- Si un TP está cerca de un cluster, mayor probabilidad de que el precio llegue.

Umbrales configurables por .env: CLUSTER_TOLERANCE_PCT, MIN_CLUSTER_SIZE, MAX_DISTANCE_PCT.
"""
import logging
from typing import Dict, List, Tuple

import numpy as np

from elite_config import env_bool, env_float, env_int

logger = logging.getLogger(__name__)

SWING_WINDOW = 5          # velas a cada lado para validar un swing
MIN_CANDLES = 30          # mínimo de velas para estimar algo
TP_ALIGN_PCT = 1.5        # un TP a <1.5% de un cluster se considera alineado
MAGNET_MAX_DIST_PCT = 3.0 # imán "útil" si está a <3% del precio
STRENGTH_CAP = 8          # toques máximos que cuentan para el bonus
MAX_TOTAL_MODIFIER = 20.0


def _enabled() -> bool:
    return env_bool("ENABLE_LIQUIDATION_HEATMAP", True)


def _empty(current_price=None) -> Dict:
    return {
        "buy_side_clusters": [],
        "sell_side_clusters": [],
        "nearest_magnet": None,
        "tp_alignment": False,
        "current_price": current_price,
    }


def estimate_liquidation_levels(candles: np.ndarray, current_price: float, lookback: int = 100) -> Dict:
    """
    Retorna dict con:
    - buy_side_clusters:  niveles por encima (liquidaciones de shorts)
    - sell_side_clusters: niveles por debajo (liquidaciones de longs)
    - nearest_magnet:     cluster más cercano que puede actuar de imán
    - tp_alignment:       se calcula aparte con check_tp_alignment()
    - current_price:      precio usado como referencia
    """
    if not _enabled():
        return _empty(current_price)

    candles = np.asarray(candles, dtype=float)
    lookback = min(lookback, len(candles))
    if lookback < MIN_CANDLES:
        return _empty(current_price)

    tolerance = env_float("CLUSTER_TOLERANCE_PCT", 0.015)
    min_size = env_int("MIN_CLUSTER_SIZE", 3)
    max_dist = env_float("MAX_DISTANCE_PCT", 0.05)

    h = candles[-lookback:, 2]
    l = candles[-lookback:, 3]
    w = SWING_WINDOW

    swing_highs, swing_lows = [], []
    for i in range(w, len(h) - w):
        if h[i] >= h[i - w:i + w + 1].max():
            swing_highs.append(float(h[i]))
        if l[i] <= l[i - w:i + w + 1].min():
            swing_lows.append(float(l[i]))

    def cluster_levels(levels: List[float]) -> List[Dict]:
        if not levels:
            return []
        levels = sorted(levels)
        clusters, current = [], [levels[0]]

        def flush():
            if len(current) >= min_size:
                clusters.append({"price": float(np.mean(current)),
                                 "strength": len(current),
                                 "touches": len(current)})

        for level in levels[1:]:
            if (level - current[0]) / current[0] < tolerance:
                current.append(level)
            else:
                flush()
                current = [level]
        flush()
        return clusters

    buy_side = [c for c in cluster_levels(swing_highs)
                if 0 < (c["price"] - current_price) / current_price < max_dist]
    sell_side = [c for c in cluster_levels(swing_lows)
                 if 0 < (current_price - c["price"]) / current_price < max_dist]
    buy_side.sort(key=lambda x: -x["strength"])
    sell_side.sort(key=lambda x: -x["strength"])

    nearest_magnet = None
    all_clusters = buy_side + sell_side
    if all_clusters:
        nearest = min(all_clusters, key=lambda c: abs(c["price"] - current_price) / current_price)
        dist = (nearest["price"] - current_price) / current_price * 100
        nearest_magnet = {
            "price": nearest["price"],
            "strength": nearest["strength"],
            "distance_pct": dist,
            "side": "above" if dist > 0 else "below",
        }

    return {
        "buy_side_clusters": buy_side[:5],
        "sell_side_clusters": sell_side[:5],
        "nearest_magnet": nearest_magnet,
        "tp_alignment": False,
        "current_price": float(current_price),
    }


def check_tp_alignment(tp1: float, tp2: float, heatmap_data: Dict, side: str) -> Tuple[bool, Dict]:
    """¿Algún TP está a menos de TP_ALIGN_PCT de un cluster del lado del trade?"""
    if not heatmap_data:
        return False, {}
    clusters = heatmap_data.get("buy_side_clusters" if side == "long" else "sell_side_clusters", [])
    ref = heatmap_data.get("current_price")

    for tp, tp_name in ((tp1, "TP1"), (tp2, "TP2")):
        if not tp:
            continue
        for cluster in clusters:
            tp_dist = abs(tp - cluster["price"]) / cluster["price"] * 100
            if tp_dist < TP_ALIGN_PCT:
                dist_from_price = ((cluster["price"] - ref) / ref * 100) if ref else tp_dist
                return True, {
                    "tp": tp_name,
                    # claves "estándar" (mismas que el imán) para que build_msg funcione con ambos
                    "price": cluster["price"],
                    "strength": cluster["strength"],
                    "distance_pct": dist_from_price,
                    # claves originales + distancia TP-cluster
                    "cluster_price": cluster["price"],
                    "cluster_strength": cluster["strength"],
                    "tp_distance_pct": tp_dist,
                }
    return False, {}


def heatmap_score_modifier(heatmap_data: Dict, candidate_side: str, tp1: float, tp2: float) -> tuple:
    """Retorna (modifier, feature | None, magnet_info | None)."""
    if not heatmap_data or not _enabled():
        return 0.0, None, None

    modifier, feature, magnet_info = 0.0, None, None

    magnet = heatmap_data.get("nearest_magnet")
    if magnet:
        in_direction = (candidate_side == "long" and magnet["side"] == "above") or \
                       (candidate_side == "short" and magnet["side"] == "below")
        if in_direction and abs(magnet["distance_pct"]) < MAGNET_MAX_DIST_PCT:
            modifier += 8 * min(magnet["strength"], STRENGTH_CAP) / 5
            feature = "liq_magnet"
            magnet_info = magnet

    aligned, info = check_tp_alignment(tp1, tp2, heatmap_data, candidate_side)
    if aligned:
        modifier += 10 * min(info["strength"], STRENGTH_CAP) / 5
        feature = "tp_cluster_aligned"
        magnet_info = info

    return min(modifier, MAX_TOTAL_MODIFIER), feature, magnet_info
