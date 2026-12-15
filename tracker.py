"""Seguimiento de señales: marca TP1 / SL / expirada y calcula estadísticas."""
import json
import os

HOUR_MS = 3_600_000
WIN_R, LOSS_R = 1.5, -1.0     # TP1 = 1.5R, SL = -1R
EXPIRE_H = 48
MAX_OPEN, MAX_CLOSED, MAX_SENT = 200, 1000, 3000
PATH = os.getenv("DATA_FILE") or ("/data/state.json" if os.path.isdir("/data") else "state.json")


def load():
    try:
        with open(PATH) as f:
            s = json.load(f)
        return {k: s.get(k, []) for k in ("open", "closed", "sent")}
    except Exception:
        return {"open": [], "closed": [], "sent": []}


def save(state):
    try:
        state["closed"] = state["closed"][-MAX_CLOSED:]
        state["sent"] = state["sent"][-MAX_SENT:]
        tmp = PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, PATH)
    except Exception as e:
        print(f"No se pudo guardar el estado ({type(e).__name__})", flush=True)


def add(state, cand, symbol, candle_ts):
    state["open"].append({
        "symbol": symbol, "base": cand.base, "side": cand.side, "entry": cand.entry,
        "sl": cand.sl, "tp1": cand.tp1, "ts": candle_ts + HOUR_MS})   # entra al cierre de la vela
    state["open"] = state["open"][-MAX_OPEN:]


def evaluate(sig, candles):
    """'SL', 'TP1', 'EXP' o None. Si SL y TP1 caen en la misma vela, cuenta SL (criterio prudente)."""
    last = None
    for ts, _o, h, l, _c, _v in (c[:6] for c in candles):
        if ts < sig["ts"]:
            continue
        last = ts
        long = sig["side"] == "long"
        if (l <= sig["sl"]) if long else (h >= sig["sl"]):
            return "SL"
        if (h >= sig["tp1"]) if long else (l <= sig["tp1"]):
            return "TP1"
    if last is not None and last - sig["ts"] >= EXPIRE_H * HOUR_MS:
        return "EXP"
    return None


def r_value(outcome):
    return {"TP1": WIN_R, "SL": LOSS_R}.get(outcome, 0.0)


def summary(closed):
    done = [c for c in closed if c["outcome"] in ("TP1", "SL")]
    if not done:
        return "📈 Aún no hay señales cerradas (TP1 o SL)."
    wins = sum(c["outcome"] == "TP1" for c in done)
    total_r = sum(r_value(c["outcome"]) for c in done)
    text = (f"📈 Resultados ({len(done)} cerradas, {len(closed) - len(done)} expiradas)\n"
            f"Aciertos (TP1): {wins} · Fallos (SL): {len(done) - wins}\n"
            f"Win rate: {wins / len(done) * 100:.0f}% · Media: {total_r / len(done):+.2f}R por señal\n"
            f"Total: {total_r:+.1f}R\n")
    for side in ("long", "short"):
        d = [c for c in done if c["side"] == side]
        if d:
            w = sum(c["outcome"] == "TP1" for c in d)
            text += f"{side.upper()}: {w}/{len(d)} ({w / len(d) * 100:.0f}%)\n"
    text += "\nCon TP1=1.5R hace falta más de un 40% de aciertos para no perder."
    if len(done) < 30:
        text += "\n⚠️ Menos de 30 señales: muestra pequeña, no concluyente."
    return text
