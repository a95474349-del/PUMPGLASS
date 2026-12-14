"""Bot mínimo: responde a /heatmap en Telegram. No genera señales ni opera."""
import asyncio
import os
import sys

import aiohttp
import ccxt.async_support as ccxt

from elite_report import liquidation_heatmap_report

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
EXCHANGE = os.getenv("EXCHANGE", "bingx").strip().lower()
SYMBOLS = [s.strip() for s in os.getenv(
    "SYMBOLS", "BTC/USDT:USDT,ETH/USDT:USDT,SOL/USDT:USDT").split(",") if s.strip()]


async def retry(fn, *args, tries=3, **kwargs):
    for i in range(tries):
        try:
            return await fn(*args, **kwargs)
        except Exception as e:
            print(f"Error del exchange ({i + 1}/{tries}): {type(e).__name__}", flush=True)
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


async def handle(session, update, client):
    msg = update.get("message") or {}
    words = (msg.get("text") or "").split()
    # Solo responde al chat configurado
    if not words or str(msg.get("chat", {}).get("id")) != CHAT_ID:
        return
    if words[0].split("@")[0].lower() == "/heatmap":
        pairs = {(EXCHANGE, s): None for s in SYMBOLS}
        text = await liquidation_heatmap_report({EXCHANGE: client}, pairs, retry)
        await telegram(session, "sendMessage", chat_id=CHAT_ID, text=text, parse_mode="HTML")


async def main():
    if not TOKEN or not CHAT_ID:
        sys.exit("Faltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID en Variables")
    client = getattr(ccxt, EXCHANGE)({"enableRateLimit": True})
    offset = 0
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=40)) as session:
            print(f"Bot en marcha ({EXCHANGE}). Escribe /heatmap en Telegram.", flush=True)
            while True:
                try:
                    for update in await telegram(session, "getUpdates", offset=offset, timeout=30):
                        offset = update["update_id"] + 1
                        await handle(session, update, client)
                except Exception as e:
                    # No imprimir la excepción completa: la URL contiene el token
                    detail = str(e) if isinstance(e, RuntimeError) else type(e).__name__
                    print(f"Error: {detail}", flush=True)
                    await asyncio.sleep(5)
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
