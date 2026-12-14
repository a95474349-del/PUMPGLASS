"""
Funding Divergence
==================
Compara el movimiento del precio (24h) con el funding rate y su tendencia
reciente para detectar posicionamiento oculto:

  bullish      precio cae + funding negativo  -> shorts pagando, riesgo de squeeze
  bearish      precio sube + funding alto     -> longs sobrecargados, riesgo de corrección
  silent_acc   precio lateral + funding negativo y bajando -> acumulación silenciosa
  silent_dist  precio lateral + funding alto y subiendo    -> distribución silenciosa

El funding se expresa como fracción (0.0001 = 0.01 % por periodo de 8h).
"""
import inspect
import logging
from statistics import mean
from typing import Dict, List, Optional, Tuple

from elite_config import env_bool, env_float

logger = logging.getLogger(__name__)

FLAT_PRICE_PCT = 1.5     # |Δ24h| por debajo => precio "lateral"
MOVE_PRICE_PCT = 2.0     # |Δ24h| por encima => movimiento claro
MIN_INTENSITY = 20       # por debajo de esto no se declara divergencia
MAX_MODIFIER = 12.0      # máximo ± puntos de score por divergencia
AGAINST_PENALTY = 4.0    # penalización si el funding extremo va contra la posición

_BULLISH = {"bullish": "funding_bull_div", "silent_acc": "funding_silent_acc"}
_BEARISH = {"bearish": "funding_bear_div", "silent_dist": "funding_silent_dist"}


def _enabled() -> bool:
    return env_bool("ENABLE_FUNDING_DIVERGENCE", True)


def _empty(funding: float = 0.0) -> Dict:
    return {
        "divergence": False,
        "type": None,
        "intensity": 0,
        "reasons": [],
        "funding": funding,
        "avg_funding": funding,
        "trend_delta": 0.0,
    }


async def fetch_funding_history(exchange, symbol: str, limit: int = 30) -> Optional[List[float]]:
    """Historial de funding (más antiguo -> más reciente) o None si no está disponible.

    Funciona con ccxt síncrono y con ccxt.async_support.
    """
    if not _enabled() or exchange is None:
        return None
    has = getattr(exchange, "has", None) or {}
    fn = getattr(exchange, "fetch_funding_rate_history", None)
    if fn is None or (has and not has.get("fetchFundingRateHistory")):
        return None
    try:
        res = fn(symbol, limit=limit)
        if inspect.isawaitable(res):
            res = await res
    except Exception as e:  # red, rate limit, símbolo sin histórico...
        logger.debug("funding history %s: %s", symbol, e)
        return None
    rows = [r for r in (res or []) if r.get("fundingRate") is not None]
    rows.sort(key=lambda r: r.get("timestamp") or 0)
    rates = [float(r["fundingRate"]) for r in rows]
    return rates or None


def _momentum(history: List[float]) -> float:
    """Media de los últimos 3 periodos menos la de los 3 anteriores (~24h vs 24h previas)."""
    if len(history) < 6:
        return 0.0
    return mean(history[-3:]) - mean(history[-6:-3])


def detect_divergence(current_price, price_change_24h, funding, funding_history=None) -> Dict:
    try:
        funding = float(funding)
        change = float(price_change_24h)
    except (TypeError, ValueError):
        return _empty()
    if not _enabled():
        return _empty(funding)

    ext_neg = env_float("FUNDING_EXTREME_NEG", -0.0003)
    ext_pos = env_float("FUNDING_EXTREME_POS", 0.0003)

    history = [float(x) for x in (funding_history or []) if x is not None]
    delta = _momentum(history)
    out = _empty(funding)
    out["avg_funding"] = mean(history[-9:]) if history else funding
    out["trend_delta"] = delta

    lean_neg = funding <= ext_neg / 3          # p.ej. <= -0.0001
    lean_pos = funding >= ext_pos * 2 / 3      # p.ej. >=  0.0002
    flat = abs(change) < FLAT_PRICE_PCT
    price_down = change <= -MOVE_PRICE_PCT
    price_up = change >= MOVE_PRICE_PCT

    kind = None
    if price_down and lean_neg:
        kind = "bullish"
    elif price_up and lean_pos:
        kind = "bearish"
    elif flat and lean_neg and (delta <= 0 or funding <= ext_neg):
        kind = "silent_acc"
    elif flat and lean_pos and (delta >= 0 or funding >= ext_pos):
        kind = "silent_dist"
    if kind is None:
        return out

    # Intensidad 0-100: magnitud del funding (50) + movimiento de precio (25) + momentum (25)
    ext = abs(ext_neg) if funding < 0 else abs(ext_pos)
    ext = ext or 0.0003
    pts = min(abs(funding) / ext, 2.0) * 25
    pts += min(25.0, abs(change) / 8 * 25) if kind in ("bullish", "bearish") else 10.0
    toward = (delta < 0) if funding < 0 else (delta > 0)
    if toward:
        pts += min(25.0, abs(delta) / ext * 25)
    intensity = int(round(min(100.0, pts)))
    if intensity < MIN_INTENSITY:
        return out

    f_pct = funding * 100
    reasons = {
        "bullish": f"🟢 Precio {change:+.1f}% (24h) con funding negativo ({f_pct:+.4f}%): shorts pagando, riesgo de squeeze alcista",
        "bearish": f"🔴 Precio {change:+.1f}% (24h) con funding alto ({f_pct:+.4f}%): longs sobrecargados, riesgo de corrección",
        "silent_acc": f"🐋 Precio lateral ({change:+.1f}%) con funding negativo ({f_pct:+.4f}%): posible acumulación silenciosa",
        "silent_dist": f"🐋 Precio lateral ({change:+.1f}%) con funding alto ({f_pct:+.4f}%): posible distribución silenciosa",
    }
    out["reasons"].append(reasons[kind])
    if toward and delta:
        out["reasons"].append(
            f"📈 Funding {'bajando' if delta < 0 else 'subiendo'} ({delta * 100:+.4f}% vs 24h previas)"
        )
    if funding <= ext_neg or funding >= ext_pos:
        out["reasons"].append("⚡ Funding en zona extrema")

    out.update(divergence=True, type=kind, intensity=intensity)
    return out


def funding_divergence_modifier(div_data: Optional[Dict], side: str) -> Tuple[float, Optional[str]]:
    """Devuelve (modificador_de_score, feature | None)."""
    if not div_data or not _enabled():
        return 0.0, None
    side = (side or "").lower()

    if div_data.get("divergence"):
        kind = div_data.get("type")
        mod = round(MAX_MODIFIER * div_data.get("intensity", 0) / 100, 2)
        if kind in _BULLISH:
            return (mod, _BULLISH[kind]) if side == "long" else (-mod, "funding_against")
        if kind in _BEARISH:
            return (mod, _BEARISH[kind]) if side == "short" else (-mod, "funding_against")

    # Sin divergencia, pero funding extremo en contra de la posición
    funding = div_data.get("funding", 0.0) or 0.0
    if side == "long" and funding >= env_float("FUNDING_EXTREME_POS", 0.0003):
        return -AGAINST_PENALTY, "funding_against"
    if side == "short" and funding <= env_float("FUNDING_EXTREME_NEG", -0.0003):
        return -AGAINST_PENALTY, "funding_against"
    return 0.0, None
