import os
import time
import requests
from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__, static_folder="static")
BINODEX_API = "https://api.binodex.app"
TIMEFRAMES = {
    "3s": 3, "5s": 5, "10s": 10, "15s": 15, "30s": 30,
    "1m": 60, "2m": 120, "5m": 300, "10m": 600,
    "15m": 900, "30m": 1800, "1h": 3600
}
SESSION = requests.Session()
SESSION.headers.update({
    "Accept": "application/json",
    "User-Agent": "QUANTUM-AI-BinoDex/1.0"
})

def binodex_get(path, params=None, timeout=20):
    response = SESSION.get(BINODEX_API + path, params=params, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    if isinstance(payload, dict) and payload.get("code", 200) not in (0, 200):
        raise RuntimeError(payload.get("message") or "BinoDex API вернул ошибку.")
    return payload

def get_pairs():
    payload = binodex_get("/v1/pairs")
    if isinstance(payload, dict):
        pairs = payload.get("data", [])
    else:
        pairs = payload
    if not isinstance(pairs, list):
        raise RuntimeError("Неизвестный формат ответа BinoDex /v1/pairs.")
    return pairs

def compact_rows(payload):
    rows = payload.get("data", payload) if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise RuntimeError("BinoDex вернул неизвестный формат свечей.")
    result = []
    for row in rows:
        try:
            if isinstance(row, (list, tuple)) and len(row) >= 5:
                stamp, opn, high, low, close = row[:5]
            elif isinstance(row, dict):
                stamp = row.get("time", row.get("timestamp"))
                opn, high, low, close = row["open"], row["high"], row["low"], row["close"]
            else:
                continue
            stamp = float(stamp)
            # BinoDex compact candles use Unix milliseconds.
            seconds = int(stamp / 1000) if stamp > 100000000000 else int(stamp)
            result.append({
                "time": seconds, "open": float(opn), "high": float(high),
                "low": float(low), "close": float(close)
            })
        except (KeyError, TypeError, ValueError):
            continue
    result.sort(key=lambda candle: candle["time"])
    deduped = {}
    for candle in result:
        deduped[candle["time"]] = candle
    return list(deduped.values())

def fetch_candles(symbol, timeframe, limit=300, category=None):
    if timeframe not in TIMEFRAMES:
        raise ValueError("Неподдерживаемый таймфрейм.")
    seconds = TIMEFRAMES[timeframe]
    # The broker API has been observed to expose 1-second and 5-second
    # compact candles. Build 3s bars from real 1s candles, never from ticks
    # or prices from another exchange.
    source_interval = "1s" if timeframe == "3s" else timeframe
    source_seconds = 1 if timeframe == "3s" else seconds
    source_limit = min(1000, limit * 3 if timeframe == "3s" else limit)
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - source_seconds * source_limit * 1000
    params = {
        "symbol": symbol,
        "interval": source_interval,
        "startTime": start_ms,
        "endTime": end_ms,
        "limit": source_limit,
        "format": "compact"
    }
    if category:
        params["category"] = category
    payload = binodex_get("/v1/klines", params=params, timeout=25)
    candles = compact_rows(payload)
    if timeframe == "3s":
        grouped = {}
        for candle in candles:
            bucket = candle["time"] - candle["time"] % 3
            if bucket not in grouped:
                grouped[bucket] = {
                    "time": bucket, "open": candle["open"], "high": candle["high"],
                    "low": candle["low"], "close": candle["close"]
                }
            else:
                bar = grouped[bucket]
                bar["high"] = max(bar["high"], candle["high"])
                bar["low"] = min(bar["low"], candle["low"])
                bar["close"] = candle["close"]
        candles = [grouped[key] for key in sorted(grouped)]
    return candles[-limit:]

@app.get("/")
def index():
    return send_from_directory("static", "index.html")

@app.get("/health")
def health():
    return jsonify({"ok": True, "service": "QUANTUM AI BinoDex", "provider": "BinoDex direct API"})

@app.get("/api/status")
def status():
    result = {
        "service": "QUANTUM AI BinoDex",
        "provider": "BinoDex direct API",
        "key_required": False
    }
    try:
        pairs = get_pairs()
        binary = [p for p in pairs if p.get("isAvailableBinary") and p.get("isOpen", True)]
        result.update({
            "connected": True,
            "venue_access": True,
            "total_pairs": len(pairs),
            "binary_pairs": len(binary),
            "message": f"Прямое подключение BinoDex работает. Доступно бинарных инструментов: {len(binary)}."
        })
    except Exception as exc:
        result.update({"connected": False, "venue_access": False, "message": str(exc)})
    return jsonify(result)

@app.get("/api/symbols")
def symbols():
    try:
        pairs = get_pairs()
        # Show instruments explicitly marked available for binary trading.
        available = [
            p for p in pairs
            if p.get("isAvailableBinary") and p.get("isOpen", True) and p.get("symbol")
        ]
        available.sort(key=lambda p: (
            -int(p.get("popularity") or 0),
            -int(p.get("payout") or 0),
            str(p.get("symbol", ""))
        ))
        return jsonify({"symbols": [{
            "symbol": p["symbol"],
            "name": p.get("fullName") or p.get("name") or p["symbol"],
            "label": p.get("label") or p.get("name") or p["symbol"],
            "category": p.get("category") or "",
            "isOTC": bool(p.get("isOTC")),
            "payout": p.get("payout"),
            "lastPrice": p.get("lastPrice"),
            "digits": p.get("digits")
        } for p in available], "count": len(available), "source": "BinoDex direct API"})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503

@app.get("/api/candles")
def candles():
    symbol = request.args.get("symbol", "").strip()
    tf = request.args.get("tf", "1m")
    category = request.args.get("category", "").strip() or None
    try:
        limit = min(max(int(request.args.get("limit", 300)), 30), 1000)
    except ValueError:
        return jsonify({"error": "Некорректный limit."}), 400
    if not symbol:
        return jsonify({"error": "Выберите инструмент BinoDex."}), 400
    try:
        bars = fetch_candles(symbol, tf, limit, category)
        if not bars:
            return jsonify({"error": "BinoDex не вернул свечи для этого инструмента и таймфрейма."}), 502
        return jsonify({"candles": bars, "symbol": symbol, "timeframe": tf, "count": len(bars), "source": "BinoDex direct API"})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else "unknown"
        return jsonify({"error": f"BinoDex klines HTTP {code}. Проверьте доступность интервала для этого инструмента."}), 502
    except Exception as exc:
        return jsonify({"error": str(exc)}), 502

def ema(values, period):
    if len(values) < period:
        return None
    alpha = 2 / (period + 1)
    value = sum(values[:period]) / period
    for price in values[period:]:
        value = price * alpha + value * (1 - alpha)
    return value

def rsi(values, period=14):
    if len(values) <= period:
        return None
    gains, losses = [], []
    for i in range(1, len(values)):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    return 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)

def macd_histogram(values):
    fast = ema(values, 12)
    slow = ema(values, 26)
    if fast is None or slow is None:
        return 0.0
    macd_line = fast - slow
    # Compare current MACD with its recent values to estimate its signal line.
    history = []
    for i in range(26, len(values) + 1):
        a, b = ema(values[:i], 12), ema(values[:i], 26)
        if a is not None and b is not None:
            history.append(a - b)
    signal_line = ema(history, 9) if len(history) >= 9 else 0.0
    return macd_line - signal_line

def analyze_direction(bars):
    closes = [float(x["close"]) for x in bars]
    if len(closes) < 60:
        raise ValueError(f"Недостаточно закрытых свечей: {len(closes)} из 60.")
    e9, e21, e50 = ema(closes, 9), ema(closes, 21), ema(closes, 50)
    e21_prev = ema(closes[:-5], 21)
    rv = rsi(closes)
    momentum = closes[-1] - closes[-6]
    macd_h = macd_histogram(closes)
    score = 0
    votes = {}

    votes["ema_short"] = 2 if e9 > e21 else -2
    votes["ema_trend"] = 2 if e21 > e50 else -2
    votes["ema_slope"] = 1 if e21_prev is not None and e21 > e21_prev else -1
    votes["momentum"] = 1 if momentum > 0 else (-1 if momentum < 0 else 0)
    votes["macd"] = 1 if macd_h > 0 else (-1 if macd_h < 0 else 0)

    # RSI is a momentum filter, not a standalone overbought/oversold trigger.
    if rv is not None:
        votes["rsi"] = 1 if rv >= 53 else (-1 if rv <= 47 else 0)
    else:
        votes["rsi"] = 0

    # Recent candle pressure: sum of the last three candle bodies.
    body_pressure = sum(float(x["close"]) - float(x["open"]) for x in bars[-3:])
    votes["candle_pressure"] = 1 if body_pressure > 0 else (-1 if body_pressure < 0 else 0)

    score = sum(votes.values())
    # Always choose the stronger side; ties are broken by the latest price impulse,
    # then by the EMA trend. HOLD is never emitted as a market direction.
    if score > 0:
        direction = "BUY"
    elif score < 0:
        direction = "SELL"
    elif momentum > 0:
        direction = "BUY"
    elif momentum < 0:
        direction = "SELL"
    else:
        direction = "BUY" if e9 >= e21 else "SELL"

    max_score = 9
    strength = round(abs(score) / max_score * 100)
    label = "Сильный" if strength >= 67 else ("Умеренный" if strength >= 34 else "Слабый")
    return {
        "direction": direction, "score": score, "max_score": max_score,
        "strength": strength, "strength_label": label, "votes": votes,
        "price": closes[-1], "rsi": round(rv, 2) if rv is not None else None,
        "ema9": round(e9, 8), "ema21": round(e21, 8), "ema50": round(e50, 8),
        "macd_histogram": macd_h
    }

@app.get("/api/signal")
def signal():
    symbol = request.args.get("symbol", "").strip()
    tf = request.args.get("tf", "1m")
    category = request.args.get("category", "").strip() or None
    if not symbol:
        return jsonify({"error": "Выберите инструмент."}), 400
    try:
        bars = fetch_candles(symbol, tf, 300, category)
        seconds = TIMEFRAMES[tf]
        now = int(time.time())
        # Only closed candles are used for signal calculation to avoid
        # changing a signal while its source candle is still forming.
        closed_bars = [bar for bar in bars if int(bar["time"]) + seconds <= now]
        analysis = analyze_direction(closed_bars)
        analysis.update({
            "symbol": symbol, "timeframe": tf, "bars_used": len(closed_bars),
            "source": "BinoDex direct API",
            "note": "Направление выбрано по закрытым свечам BinoDex. Сила — оценка согласованности индикаторов, не вероятность выигрыша."
        })
        return jsonify(analysis)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 422
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else "unknown"
        return jsonify({"error": f"BinoDex klines HTTP {code}. Этот интервал может быть недоступен."}), 502
    except Exception as exc:
        return jsonify({"error": str(exc)}), 502

@app.get("/api/backtest")
def backtest():
    symbol = request.args.get("symbol", "").strip()
    tf = request.args.get("tf", "1m")
    category = request.args.get("category", "").strip() or None
    if not symbol:
        return jsonify({"error": "Выберите инструмент."}), 400
    try:
        bars = fetch_candles(symbol, tf, 300, category)
        seconds = TIMEFRAMES[tf]
        now = int(time.time())
        bars = [bar for bar in bars if int(bar["time"]) + seconds <= now]
        if len(bars) < 100:
            return jsonify({"error": f"Для теста нужно не менее 100 закрытых свечей; получено {len(bars)}."}), 422
        wins = losses = draws = 0
        # Chronological walk-forward test: every signal sees only candles
        # that existed before the next candle being evaluated.
        first = max(60, len(bars) - 180)
        for i in range(first, len(bars) - 1):
            try:
                prediction = analyze_direction(bars[:i])["direction"]
            except ValueError:
                continue
            delta = float(bars[i + 1]["close"]) - float(bars[i]["close"])
            if delta == 0:
                draws += 1
            elif (prediction == "BUY" and delta > 0) or (prediction == "SELL" and delta < 0):
                wins += 1
            else:
                losses += 1
        resolved = wins + losses
        return jsonify({
            "symbol": symbol, "timeframe": tf, "wins": wins, "losses": losses,
            "draws": draws, "trades": resolved + draws,
            "accuracy": round(wins / resolved * 100, 2) if resolved else None,
            "method": "walk-forward, next-candle close direction, chronological",
            "source": "BinoDex direct API"
        })
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 422
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else "unknown"
        return jsonify({"error": f"BinoDex klines HTTP {code}. Этот интервал может быть недоступен."}), 502
    except Exception as exc:
        return jsonify({"error": str(exc)}), 502

@app.errorhandler(404)
def not_found(_):
    return jsonify({"error": "Not found"}), 404

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "10000")))
