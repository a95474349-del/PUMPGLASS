"""
Long/Short Ratio
================
Sentimiento de cuentas long vs short (Binance Futures, endpoint público
globalLongShortAccountRatio). Un ratio extremo indica crowding: el lado
sobrecargado es combustible para un squeeze en sentido contrario.
"""
import logging
from statistics import mean
from typing import Dict, List, Optional, Tuple

from elite_config import env_bool, env_float

logger = logging.getLogger(__name__)

BINANCE_URL = "https://fapi.binance.com/futures/data/globalLongShortAccountRatio"
BASE_MODIFIER = 6.0
MAX_EXTRA = 4.0


def _enabled() -> bool:
    return env_bool("ENABLE_LS_RATIO", True)


def parse_binance_rows(rows) -> Optional[List[Dict]]:
    """Convierte la respuesta de Binance en una lista ascendente por tiempo."""
    if not isinstance(rows, list) or not rows:
        return None
    out = []
    for r in rows:
        try:
            out.append({
                "ratio": float(r["longShortRatio"]),
                "long_pct": float(r["longAccount"]) * 100,
                "short_pct": float(r["shortAccount"]) * 100,
                "ts": int(r.get("timestamp", 0)),
            })
        except (KeyError, TypeError, ValueError):
            continue
    out.sort(key=lambda x: x["ts"])
    return out or None


async def fetch_long_short_ratio(base: str, period: str = "1h", limit: int = 30,
                                 session=None, timeout: float = 8.0) -> Optional[List[Dict]]:
    """Historial del ratio para {base}USDT, o None si falla / está desactivado."""
    if not _enabled():
        return None
    try:
        import aiohttp
    except ImportError:
        logger.warning("aiohttp no instalado: Long/Short Ratio desactivado")
        return None

    params = {"symbol": f"{base.upper()}USDT", "period": period, "limit": limit}
    own = session is None
    try:
        if own:
            session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout))
        async with session.get(BINANCE_URL, params=params) as resp:
            if resp.status != 200:
                logger.debug("L/S ratio %s -> HTTP %s", base, resp.status)
                return None
            return parse_binance_rows(await resp.json())
    except Exception as e:
        logger.debug("L/S ratio %s: %s", base, e)
        return None
    finally:
        if own and session is not None:
            await session.close()


def _neutral() -> Dict:
    return {"sentiment": "neutral", "ratio": 1.0, "long_pct": 50.0, "short_pct": 50.0,
            "trend": "estable", "excess": 0.0, "reasons": []}


def analyze_sentiment(ls_data: Optional[List[Dict]]) -> Dict:
    if not _enabled() or not ls_data:
        return _neutral()

    ext_long = env_float("LS_RATIO_EXTREME_LONG", 2.5)
    ext_short = env_float("LS_RATIO_EXTREME_SHORT", 0.4)

    last = ls_data[-1]
    ratio = last["ratio"]
    prev = [x["ratio"] for x in ls_data[-6:-1]]
    change = (ratio - mean(prev)) / mean(prev) if prev and mean(prev) else 0.0
    trend = "subiendo" if change > 0.05 else "bajando" if change < -0.05 else "estable"

    out = _neutral()
    out.update(ratio=ratio, long_pct=last["long_pct"], short_pct=last["short_pct"], trend=trend)

    if ratio >= ext_long:
        out["sentiment"] = "crowded_long"
        out["excess"] = min(1.0, (ratio - ext_long) / ext_long)
        out["reasons"].append(f"⚠️ Longs sobrecargados ({last['long_pct']:.0f}% de las cuentas): combustible para long squeeze")
    elif ratio <= ext_short:
        out["sentiment"] = "crowded_short"
        out["excess"] = min(1.0, (ext_short - ratio) / ext_short)
        out["reasons"].append(f"⚠️ Shorts sobrecargados ({last['short_pct']:.0f}% de las cuentas): combustible para short squeeze")
    if out["sentiment"] != "neutral" and trend != "estable":
        out["reasons"].append(f"Ratio {trend} ({change * 100:+.0f}% vs media reciente)")
    return out


def ls_ratio_modifier(sentiment: Optional[Dict], side: str) -> Tuple[float, Optional[str]]:
    """Operar a favor del lado sobrecargado penaliza; operar contra él (squeeze) suma."""
    if not sentiment or not _enabled():
        return 0.0, None
    kind = sentiment.get("sentiment")
    if kind not in ("crowded_long", "crowded_short"):
        return 0.0, None
    side = (side or "").lower()
    mag = round(BASE_MODIFIER + MAX_EXTRA * sentiment.get("excess", 0.0), 2)

    if kind == "crowded_long":
        return (-mag, "ls_crowding_long") if side == "long" else (mag, "ls_squeeze_setup")
    return (-mag, "ls_crowding_short") if side == "short" else (mag, "ls_squeeze_setup")
