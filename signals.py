"""Señales en velas cerradas de 1h: retroceso a la EMA20 a favor de la tendencia.
Estrategia sencilla y SIN validar con backtest."""
from types import SimpleNamespace

import numpy as np

from elite_report import fmt_price, format_elite_sections

MIN_CANDLES = 220
LABELS = {
    "funding_bull_div": "🟢 Funding a favor de subida",
    "funding_bear_div": "🔴 Funding a favor de bajada",
    "funding_silent_acc": "🐋 Posible acumulación (funding)",
    "funding_silent_dist": "🐋 Posible distribución (funding)",
    "funding_against": "⚠️ Funding en contra",
    "ls_squeeze_setup": "💥 Posible squeeze a favor",
    "ls_crowding_long": "⚠️ Demasiados longs",
    "ls_crowding_short": "⚠️ Demasiados shorts",
    "liq_magnet": "🧲 Imán a favor",
    "tp_cluster_aligned": "🎯 TP cerca de una zona",
}


def ema(x, n):
    out = np.empty_like(x)
    out[0] = x[0]
    k = 2 / (n + 1)
    for i in range(1, len(x)):
        out[i] = x[i] * k + out[i - 1] * (1 - k)
    return out


def adx(h, l, c, n=14):
    """ADX de Wilder: fuerza de la tendencia (por debajo de ~20 el mercado está lateral)."""
    up, dn = h[1:] - h[:-1], l[:-1] - l[1:]
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = np.maximum(h[1:] - l[1:], np.maximum(abs(h[1:] - c[:-1]), abs(l[1:] - c[:-1])))
    if len(tr) < 2 * n:
        return 0.0
    def wilder(x):
        out = np.empty(len(x) - n + 1)
        out[0] = x[:n].sum()
        for i in range(1, len(out)):
            out[i] = out[i - 1] - out[i - 1] / n + x[n - 1 + i]
        return out
    atr_w = wilder(tr)
    pdi, mdi = 100 * wilder(pdm) / atr_w, 100 * wilder(mdm) / atr_w
    dx = 100 * abs(pdi - mdi) / np.maximum(pdi + mdi, 1e-12)
    return float(dx[-n:].mean())


def analyze(exchange_name, symbol, base, raw_candles, tick_size, funding, regime, sl_buffer_mult=1.0):
    c = np.array(raw_candles, dtype=float)
    if len(c) < MIN_CANDLES:
        return None
    o, h, l, close, vol = c[:, 1], c[:, 2], c[:, 3], c[:, 4], c[:, 5]
    e20, e50, e200 = ema(close, 20), ema(close, 50), ema(close, 200)
    atr = np.mean(np.maximum(h[-14:] - l[-14:],
                  np.maximum(abs(h[-14:] - close[-15:-1]), abs(l[-14:] - close[-15:-1]))))
    rel_vol = vol[-1] / (np.mean(vol[-21:-1]) or 1)
    price = float(close[-1])

    # Tendencia + cruce de vuelta de la EMA20 + volumen no inferior a la media
    if e50[-1] > e200[-1] and close[-2] <= e20[-2] and price > e20[-1] and price > o[-1] and rel_vol >= 1:
        side, d, sl = "long", 1, float(l[-10:].min() - 0.2 * atr)
    elif e50[-1] < e200[-1] and close[-2] >= e20[-2] and price < e20[-1] and price < o[-1] and rel_vol >= 1:
        side, d, sl = "short", -1, float(h[-10:].max() + 0.2 * atr)
    else:
        return None

    # Filtros de calidad: tendencia con fuerza, EMA50 inclinada a favor y precio no estirado
    if adx(h, l, close) < 20 or (e50[-1] - e50[-6]) * d <= 0 or abs(price - e50[-1]) / e50[-1] > 0.06:
        return None

    risk = abs(price - sl)
    if not 0.003 <= risk / price <= 0.05:   # stop demasiado pegado o demasiado lejos
        return None
    return SimpleNamespace(
        base=base, side=side, entry=price, sl=sl, tp1=price + d * 1.5 * risk,
        tp2=price + d * 2.5 * risk, rel_vol=float(rel_vol), score=0.0, features=set())


def build_msg(c, exchange_name):
    head = "🟢 LONG" if c.side == "long" else "🔴 SHORT"
    risk = abs(c.entry - c.sl) / c.entry * 100
    feats = ", ".join(LABELS[f] for f in sorted(c.features) if f in LABELS)
    extra = f"\n\n{feats}" if feats else ""
    return (f"<b>{head} · {c.base}/USDT</b> · {exchange_name.upper()} · 1h\n\n"
            f"➡️ Entrada: <code>{fmt_price(c.entry)}</code>\n"
            f"🛑 SL: <code>{fmt_price(c.sl)}</code> ({risk:.2f}%)\n"
            f"🎯 TP1: <code>{fmt_price(c.tp1)}</code> (1.5R)\n"
            f"🎯 TP2: <code>{fmt_price(c.tp2)}</code> (2.5R)\n"
            f"📊 Volumen: {c.rel_vol:.1f}x la media{extra}{format_elite_sections(c)}\n\n"
            f"⚠️ Estrategia sin validar. No es consejo financiero.")


def describe(raw_candles):
    """Resumen corto de por qué un par no da señal."""
    c = np.array(raw_candles, dtype=float)
    if len(c) < MIN_CANDLES:
        return "pocas velas"
    close = c[:, 4]
    e20, e50, e200 = ema(close, 20), ema(close, 50), ema(close, 200)
    trend = "alcista" if e50[-1] > e200[-1] else "bajista"
    dist = (close[-1] - e20[-1]) / e20[-1] * 100
    return f"tendencia {trend}, precio {dist:+.1f}% vs EMA20"
