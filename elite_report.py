"""Formato Telegram (HTML) de las capas élite y reporte /heatmap."""
import html
import logging

import numpy as np

logger = logging.getLogger(__name__)


def fmt_price(p) -> str:
    """Decimales adaptativos: sirve igual para BTC que para PEPE."""
    p = float(p)
    if p >= 1000:
        return f"{p:,.2f}"
    if p >= 1:
        return f"{p:.4f}"
    if p >= 0.01:
        return f"{p:.5f}"
    return f"{p:.8f}"


def format_elite_sections(c) -> str:
    """Texto a añadir al final del mensaje de señal (build_msg). Vacío si no hay nada relevante."""
    out = ""

    div = getattr(c, "funding_divergence", None)
    if div and div.get("divergence"):
        n = max(0, min(10, int(div["intensity"] / 10)))
        out += (
            f"\n\n<b>📊 FUNDING DIVERGENCE</b>\n"
            f"Intensidad: <code>{int(div['intensity']):2d}/100</code> {'█' * n}{'░' * (10 - n)}\n"
        )
        for reason in div["reasons"][:3]:
            out += f"{html.escape(reason)}\n"

    ls = getattr(c, "ls_sentiment", None)
    if ls and ls.get("sentiment") != "neutral":
        out += (
            f"\n<b>👥 LONG/SHORT RATIO</b>\n"
            f"  • Ratio: <code>{ls['ratio']:.2f}</code> "
            f"({ls['long_pct']:.0f}% longs / {ls['short_pct']:.0f}% shorts)\n"
            f"  • Tendencia: {html.escape(str(ls['trend']))}\n"
        )
        for reason in ls["reasons"][:2]:
            out += f"{html.escape(reason)}\n"

    magnet = getattr(c, "magnet_info", None)
    if magnet:
        out += (
            f"\n<b>🧲 LIQUIDATION MAGNET</b>\n"
            f"  • Nivel objetivo: <code>${fmt_price(magnet.get('price', 0))}</code>\n"
            f"  • Distancia: <code>{magnet.get('distance_pct', 0):+.1f}%</code>\n"
            f"  • Fuerza del cluster: <code>{magnet.get('strength', magnet.get('cluster_strength', 0))}</code> toques\n"
        )
    return out


async def liquidation_heatmap_report(clients: dict, regime_state: dict, retry, max_pairs: int = 10) -> str:
    """Reporte para el comando /heatmap.

    clients       -> dict exchange_name -> instancia ccxt (se usa la primera)
    regime_state  -> dict {(exchange_name, symbol): regime}
    retry         -> tu helper: await retry(fn, *args, **kwargs)
    """
    from liquidation_heatmap import estimate_liquidation_levels

    client = list(clients.values())[0]
    seen, pairs = set(), []
    for (_ex, sym), _regime in list(regime_state.items()):
        if sym in seen:
            continue
        seen.add(sym)
        if len(pairs) >= max_pairs:
            break
        try:
            raw = await retry(client.fetch_ohlcv, sym, "1h", limit=100)
            if raw and len(raw) >= 50:
                candles = np.array(raw, dtype=float)
                price = float(candles[-1, 4])
                pairs.append({"symbol": sym, "price": price,
                              "heatmap": estimate_liquidation_levels(candles, price)})
        except Exception as e:
            logger.debug("heatmap %s: %s", sym, e)

    if not pairs:
        return "🧲 Aún no hay datos de heatmap. Espera 1-2 ciclos."

    lines = [f"🧲 <b>Heatmap de Liquidaciones (Top {len(pairs)})</b>\n"]
    for pair in pairs:
        base = html.escape(pair["symbol"].split("/")[0])
        hm = pair["heatmap"]
        lines.append(f"<b>{base}</b> @ ${fmt_price(pair['price'])}")

        m = hm.get("nearest_magnet")
        if m:
            arrow = "↑" if m["side"] == "above" else "↓"
            lines.append(f"  {arrow} Imán: ${fmt_price(m['price'])} ({m['distance_pct']:+.1f}%) · Fuerza: {m['strength']}")
        top = hm.get("buy_side_clusters", [])[:2]
        if top:
            lines.append("  🔴 Shorts liq: " + ", ".join(f"${fmt_price(c['price'])}({c['strength']})" for c in top))
        top = hm.get("sell_side_clusters", [])[:2]
        if top:
            lines.append("  🟢 Longs liq: " + ", ".join(f"${fmt_price(c['price'])}({c['strength']})" for c in top))
        lines.append("")

    lines.append("💡 <i>Los precios con más toques son imanes de liquidaciones.</i>")
    return "\n".join(lines)
