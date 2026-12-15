"""Bot: analiza todos los perpetuos USDT de BingX, envía señales a Telegram
y responde a /heatmap, /estado y /escanear. No opera."""
import asyncio
import os
import sys
import time

import aiohttp
import ccxt.async_support as ccxt

from elite_layers import analyze_with_elite_layers
from elite_report import liquidation_heatmap_report
import tracker
from signals import analyze, build_msg, describe

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
EXCHANGE = os.getenv("EXCHANGE", "bingx").strip().lower()
# SYMBOLS vacío o ALL = todos los perpetuos USDT; o una lista "BTC/USDT:USDT,ETH/USDT:USDT"
SYMBOLS_ENV = os.getenv("SYMBOLS", "ALL").strip()
MIN_VOLUME = float(os.getenv("MIN_VOLUME_USDT", "1000000"))   # volumen 24h mínimo
MAX_SIGNALS = int(os.getenv("MAX_SIGNALS_PER_SCAN", "10"))     # tope de avisos por hora
CONCURRENCY = int(os.getenv("CONCURRENCY", "5"))
HOUR_MS = 3_600_000

SYMBOLS = []
status = {"scan": "todavía ninguno", "ok": 0, "sent": 0, "found": 0, "pairs": {}}
STATE = tracker.load()
sent_keys = set(STATE["sent"])


async def retry(fn, *args, tries=3, **kwargs):
    for i in range(tries):
        try:
            return await fn(*args, **kwargs)
        except Exception as e:
            if i == tries - 1:
                raise
            await asyncio.sleep(2 ** i)


async def telegram(session, method, **data):
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    async with session.post(url, json=data) as resp:
        body = await resp.json()
    if not body.get("ok"):
        raise RuntimeError(f"Telegram {method}: {body.get('description')}")
    return body["result"]


async def load_symbols(client):
    """Lista de símbolos a vigilar, ordenados por volumen 24h (de mayor a menor)."""
    await retry(client.load_markets)
    if SYMBOLS_ENV and SYMBOLS_ENV.upper() != "ALL":
        return [s.strip() for s in SYMBOLS_ENV.split(",") if s.strip() in client.markets]
    syms = [s for s, m in client.markets.items()
            if m.get("swap") and m.get("linear") and m.get("quote") == "USDT"
            and m.get("active") is not False]
    try:
        tickers = await retry(client.fetch_tickers, syms)
        vol = {s: (tickers.get(s) or {}).get("quoteVolume") or 0 for s in syms}
        syms = [s for s in syms if vol[s] >= MIN_VOLUME]
        syms.sort(key=lambda s: -vol[s])
    except Exception as e:
        print(f"Sin tickers ({type(e).__name__}): se usan todos sin filtro de volumen", flush=True)
    return syms


async def scan_one(client, symbol, sem):
    async with sem:
        try:
            raw = await retry(client.fetch_ohlcv, symbol, "1h", limit=300)
            now = time.time() * 1000
            raw = [r for r in raw if r[0] + HOUR_MS <= now]   # solo velas cerradas
            if not raw or now - raw[-1][0] > 2 * HOUR_MS:
                return None
            status["pairs"][symbol] = describe(raw)
            status["ok"] += 1
            key = f"{symbol}|{raw[-1][0]}"
            if key in sent_keys:
                return None
            try:
                funding = (await client.fetch_funding_rate(symbol)).get("fundingRate") or 0.0
            except Exception:
                funding = 0.0
            cand = await analyze_with_elite_layers(
                analyze, client, EXCHANGE, symbol, symbol.split("/")[0], raw, 0.0, funding, None)
            return (key, cand) if cand else None
        except Exception as e:
            print(f"{symbol}: {type(e).__name__}", flush=True)
            return None


async def check_one(session, client, sig, sem):
    async with sem:
        try:
            candles = await retry(client.fetch_ohlcv, sig["symbol"], "1h", since=sig["ts"], limit=100)
            outcome = tracker.evaluate(sig, candles)
        except Exception as e:
            print(f"Seguimiento {sig['symbol']}: {type(e).__name__}", flush=True)
            return
        if not outcome:
            return
        STATE["open"].remove(sig)
        STATE["closed"].append({**sig, "outcome": outcome})
        txt = {"TP1": "✅ TP1 alcanzado (+1.5R)", "SL": "❌ SL tocado (-1R)",
               "EXP": "⌛ Expirada tras 48h sin TP1 ni SL"}[outcome]
        try:
            await telegram(session, "sendMessage", chat_id=CHAT_ID,
                           text=f"{txt}\n{sig['base']}/USDT {sig['side'].upper()} · entrada {sig['entry']:g}")
        except Exception as e:
            print(f"Envío fallido: {type(e).__name__}", flush=True)


async def update_open(session, client, sem):
    await asyncio.gather(*(check_one(session, client, s, sem) for s in list(STATE["open"])))


async def scan(session, client):
    global SYMBOLS
    if not SYMBOLS:
        SYMBOLS = await load_symbols(client)
    status.update(ok=0, pairs={})
    sem = asyncio.Semaphore(CONCURRENCY)
    results = await asyncio.gather(*(scan_one(client, s, sem) for s in SYMBOLS))
    await update_open(session, client, sem)
    # Orden: volumen relativo (tope 3) + un poco del ajuste de las capas élite
    found = sorted((r for r in results if r), key=lambda r: -(min(r[1].rel_vol, 3) + r[1].score / 4))
    status["found"] = len(found)
    for key, cand in found[:MAX_SIGNALS]:
        try:
            await telegram(session, "sendMessage", chat_id=CHAT_ID,
                           text=build_msg(cand, EXCHANGE), parse_mode="HTML")
            sent_keys.add(key)
            STATE["sent"].append(key)
            symbol, ts = key.rsplit("|", 1)
            tracker.add(STATE, cand, symbol, int(ts))
            status["sent"] += 1
        except Exception as e:
            print(f"Envío fallido: {type(e).__name__}", flush=True)
    tracker.save(STATE)
    status["scan"] = time.strftime("%H:%M UTC", time.gmtime())
    print(f"Escaneo: {status['ok']}/{len(SYMBOLS)} pares, {len(found)} señales, "
          f"{status['sent']} enviadas desde el arranque", flush=True)


async def scan_loop(session, client):
    last_hour = None
    while True:
        hour = int((time.time() - 20) // 3600)   # 20 s de margen tras el cierre
        if hour != last_hour:
            try:
                await scan(session, client)
            except Exception as e:
                print(f"Escaneo fallido: {type(e).__name__}", flush=True)
            last_hour = hour
        await asyncio.sleep(30)


def estado_text():
    pairs = status["pairs"]
    up = sum("alcista" in v for v in pairs.values())
    text = (f"✅ En marcha ({EXCHANGE})\nÚltimo escaneo: {status['scan']}\n"
            f"Pares leídos: {status['ok']}/{len(SYMBOLS)}\n"
            f"Señales en el último escaneo: {status['found']}\n"
            f"Señales enviadas desde el arranque: {status['sent']}\n")
    if pairs:
        text += f"Tendencia alcista: {up} · bajista: {len(pairs) - up}\n"
    if 0 < len(pairs) <= 15:
        text += "\n" + "\n".join(f"{k.split('/')[0]}: {v}" for k, v in pairs.items()) + "\n"
    return text + "\nSin señal = no se dan las condiciones (normal)."


async def handle(session, update, client):
    msg = update.get("message") or {}
    words = (msg.get("text") or "").split()
    if not words or str(msg.get("chat", {}).get("id")) != CHAT_ID:   # solo tu chat
        return
    cmd = words[0].split("@")[0].lower()
    if cmd == "/estado":
        await telegram(session, "sendMessage", chat_id=CHAT_ID, text=estado_text())
    elif cmd == "/escanear":
        await telegram(session, "sendMessage", chat_id=CHAT_ID, text="🔎 Escaneando…")
        await scan(session, client)
        await telegram(session, "sendMessage", chat_id=CHAT_ID, text=estado_text())
    elif cmd == "/resultados":
        await telegram(session, "sendMessage", chat_id=CHAT_ID,
                       text=tracker.summary(STATE["closed"]) + f"\nAbiertas ahora: {len(STATE['open'])}")
    elif cmd == "/heatmap":
        if not SYMBOLS:
            SYMBOLS.extend(await load_symbols(client))
        pairs = {(EXCHANGE, s): None for s in SYMBOLS[:10]}   # los 10 de más volumen
        text = await liquidation_heatmap_report({EXCHANGE: client}, pairs, retry)
        await telegram(session, "sendMessage", chat_id=CHAT_ID, text=text, parse_mode="HTML")


async def main():
    if not TOKEN or not CHAT_ID:
        sys.exit("Faltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID en Variables")
    client = getattr(ccxt, EXCHANGE)({"enableRateLimit": True, "options": {"defaultType": "swap"}})
    offset = 0
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=40)) as session:
            print(f"Bot en marcha ({EXCHANGE}). Señales activas; comandos /heatmap, /estado, /escanear y /resultados.",
                  flush=True)
            scanner = asyncio.create_task(scan_loop(session, client))
            while True:
                try:
                    for update in await telegram(session, "getUpdates", offset=offset, timeout=30):
                        offset = update["update_id"] + 1
                        asyncio.create_task(handle(session, update, client))   # no bloquea el polling
                except Exception as e:
                    # No imprimir la excepción completa: la URL contiene el token
                    detail = str(e) if isinstance(e, RuntimeError) else type(e).__name__
                    print(f"Error: {detail}", flush=True)
                    await asyncio.sleep(5)
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
