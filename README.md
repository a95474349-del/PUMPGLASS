# PumpGlass – Capas élite (Funding Divergence · Long/Short Ratio · Liquidation Heatmap)

Paquete **complementario** para tu bot: se copia a la carpeta donde está tu bot y se conecta
en 4 puntos. No incluye el bot base (no estaba en los archivos recibidos).

## Contenido

| Archivo | Qué es |
|---|---|
| `funding_divergence.py` | Capa 1: divergencia precio vs funding (+ historial vía ccxt) |
| `long_short_ratio.py` | Capa 2: ratio long/short de Binance Futures (endpoint público) |
| `liquidation_heatmap.py` | Capa 3: clusters de swing points como "imanes" de liquidación |
| `elite_layers.py` | Orquestador: llama a tu `analyze()` y aplica las 3 capas |
| `elite_report.py` | Texto HTML para Telegram + reporte `/heatmap` |
| `elite_config.py` | Lectura de `.env` (flags y umbrales) |
| `INTEGRAR.md` | Cambios a pegar en tu bot |
| `.env.example` | Variables a añadir a tu `.env` |

## Instalación

1. Copia los `.py` a la carpeta de tu bot.
2. `pip install -r requirements.txt`
3. Añade el contenido de `.env.example` a tu `.env`.
4. Sigue `INTEGRAR.md`.

Para desactivar una capa: `ENABLE_..._=false` en el `.env`; esa capa pasa a ser neutra.

## Qué cambió respecto a los fragmentos originales

- **Faltaban dos módulos**: `funding_divergence.py` y `long_short_ratio.py` se importaban pero no existían.
  Están escritos a partir de las firmas que usaban los fragmentos (`detect_divergence`, `analyze_sentiment`, etc.).
- **El `.env` no se leía en ningún sitio** (los umbrales estaban fijos en el código). Ahora todos los módulos leen los flags y umbrales.
- **`analyze()` se ejecuta primero**: antes se pedía funding history y L/S ratio para *todos* los símbolos,
  aunque no hubiera señal (muchas llamadas inútiles y riesgo de rate-limit).
- **Capas aisladas**: si una falla (red, símbolo sin datos), la señal sigue sin ella.
- **Bug del imán**: si el TP estaba alineado con un cluster, `magnet_info` no traía `price` y el mensaje mostraba `$0.0000`.
- **Precios con decimales adaptativos** (`fmt_price`): un token a 0.00001 ya no se ve como `$0.0000`.
- `LABELS.update({...})` en vez de redefinir `LABELS` (que borraba tus labels existentes).
- Modificadores del heatmap con tope (el original crecía sin límite con la fuerza del cluster).
- `/heatmap` ya no repite el mismo símbolo si está en varios exchanges.
- Cambio de 24h calculado con 24 barras reales (el original usaba `candles[-24]`, que son 23h).

## Avisos honestos

- **Probado con datos sintéticos y mocks, no contra Binance en vivo** (el entorno donde lo preparé no tiene acceso).
  Antes de fiarte, ejecuta una vez `fetch_long_short_ratio("BTC")` desde tu servidor. Binance bloquea algunas regiones/IPs.
- Los pesos de score (±12 funding, ±6-10 L/S, hasta +20 heatmap) son heurísticos. **No están validados con backtest.**
  Están como constantes al inicio de cada módulo para que los ajustes.
- El "heatmap" es una estimación por swing points, no datos reales de liquidaciones (como los de Coinglass).
- Supuestos sobre tu bot: `candidate.side` es `"long"`/`"short"`, `candidate.score` es numérico y `candidate.features`
  es un `set` (o lista). `analyze()` puede ser síncrona o async.

## Señales (main.py + signals.py)

Velas cerradas de 1h: tendencia EMA50/EMA200, cruce de vuelta de la EMA20 y volumen. Sin backtest. Comandos: /heatmap, /estado, /escanear, /resultados. Guarda el estado en DATA_FILE (en Railway, monta un Volume en /data para que sobreviva a los reinicios).
