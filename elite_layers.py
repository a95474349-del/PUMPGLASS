"""Orquestador: ejecuta analyze() y enriquece el candidato con las 3 capas élite."""
import asyncio
import inspect
import logging

import numpy as np

from funding_divergence import fetch_funding_history, detect_divergence, funding_divergence_modifier
from long_short_ratio import fetch_long_short_ratio, analyze_sentiment, ls_ratio_modifier
from liquidation_heatmap import estimate_liquidation_levels, heatmap_score_modifier

logger = logging.getLogger(__name__)


def _add_feature(candidate, feat):
    if not feat:
        return
    feats = candidate.features
    (feats.add if hasattr(feats, "add") else feats.append)(feat)


async def analyze_with_elite_layers(
    analyze_fn,            # tu analyze(exchange_name, symbol, base, raw_candles, tick_size, funding, regime, sl_buffer_mult)
    exchange_instance,     # instancia ccxt
    exchange_name: str,
    symbol: str,
    base: str,
    raw_candles,
    tick_size: float,
    funding: float,
    regime,
    sl_buffer_mult: float = 1.0,
    bars_per_day: int = 24,   # 24 si las velas son de 1h
):
    # 1. Primero el análisis normal: si no hay candidato no gastamos llamadas a la API.
    candidate = analyze_fn(exchange_name, symbol, base, raw_candles, tick_size,
                           funding, regime, sl_buffer_mult)
    if inspect.isawaitable(candidate):
        candidate = await candidate
    if not candidate:
        return None

    candles = np.array(raw_candles, dtype=float)
    price = float(candles[-1, 4])

    # 2. Datos externos en paralelo
    funding_history, ls_data = await asyncio.gather(
        fetch_funding_history(exchange_instance, symbol, limit=30),
        fetch_long_short_ratio(base, period="1h"),
        return_exceptions=True,
    )
    if isinstance(funding_history, Exception):
        funding_history = None
    if isinstance(ls_data, Exception):
        ls_data = None

    # 3. Cada capa aislada: si una falla, la señal sigue su camino sin ella.
    try:
        ref = candles[-(bars_per_day + 1), 4] if len(candles) > bars_per_day else candles[0, 4]
        change_24h = (price - ref) / ref * 100
        div = detect_divergence(price, change_24h, funding, funding_history)
        mod, feat = funding_divergence_modifier(div, candidate.side)
        candidate.score += mod
        _add_feature(candidate, feat)
        candidate.funding_divergence = div
    except Exception:
        logger.exception("funding divergence %s", symbol)

    try:
        sent = analyze_sentiment(ls_data)
        mod, feat = ls_ratio_modifier(sent, candidate.side)
        candidate.score += mod
        _add_feature(candidate, feat)
        candidate.ls_sentiment = sent
    except Exception:
        logger.exception("long/short ratio %s", symbol)

    try:
        heat = estimate_liquidation_levels(candles, price)
        mod, feat, magnet = heatmap_score_modifier(heat, candidate.side, candidate.tp1, candidate.tp2)
        candidate.score += mod
        _add_feature(candidate, feat)
        candidate.heatmap_data = heat
        candidate.magnet_info = magnet
    except Exception:
        logger.exception("liquidation heatmap %s", symbol)

    return candidate
