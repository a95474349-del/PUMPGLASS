# Cómo integrar las capas élite en tu bot

Copia en la carpeta del bot: elite_config.py, elite_layers.py, elite_report.py,
funding_divergence.py, liquidation_heatmap.py y long_short_ratio.py.
No pegues encima los archivos Qwen_*: son los fragmentos originales.

## 1. Arriba del archivo del bot (después de definir LABELS)

```python
from elite_layers import analyze_with_elite_layers
from elite_report import format_elite_sections, liquidation_heatmap_report

LABELS.update({
    "funding_bull_div": "🟢 Divergencia Funding Alcista",
    "funding_bear_div": "🔴 Divergencia Funding Bajista",
    "funding_silent_acc": "🐋 Acumulación Silenciosa (Funding)",
    "funding_silent_dist": "🐋 Distribución Silenciosa (Funding)",
    "funding_against": "⚠️ Funding contra posición",
    "ls_squeeze_setup": "💥 Setup Squeeze (LS Ratio)",
    "ls_crowding_long": "⚠️ Crowding Longs",
    "ls_crowding_short": "⚠️ Crowding Shorts",
    "liq_magnet": "🧲 Imán de Liquidaciones",
    "tp_cluster_aligned": "🎯 TP Alineado con Cluster",
})
```

## 2. En scan_symbol, sustituye la llamada a analyze()

Borra también la línea `from signals import analyze_with_elite_layers` si la tienes.

```python
cand = await analyze_with_elite_layers(
    analyze, ex, name, sym, m["base"], raw, tick_size(ex, m, raw[-1][4]),
    funding.get(sym), regime, sl_x,
    bars_per_day=max(1, int(86_400_000 // tf_ms)),
)
```

## 3. En build_msg

Si ya pegaste las secciones FUNDING DIVERGENCE, LONG/SHORT y LIQUIDATION, bórralas.
En el `return`, deja así la parte donde iban:

```python
f"📊 Vol rel: {c.rel_vol:.1f}x{fund}{hist}{size}{format_elite_sections(c)}{vol_line(c.base)}\n"
```

## 4. En on_cmd, junto a los demás comandos

```python
elif cmd == "/heatmap":
    await tg.send(await liquidation_heatmap_report(clients, regime_state, retry), chat)
```

## 5. requirements.txt

```
numpy
aiohttp
ccxt
```
Añade además las otras librerías que use tu bot.
