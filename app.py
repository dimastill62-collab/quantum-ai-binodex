import os
import requests
from flask import Flask, jsonify, request, send_from_directory, Response, stream_with_context

app = Flask(__name__, static_folder="static")
BASE = "https://otcharts.com"
VENUE = "binodex"
TIMEFRAMES = {
    "3s": 3, "5s": 5, "10s": 10, "15s": 15, "30s": 30,
    "1m": 60, "2m": 120, "5m": 300, "10m": 600,
    "15m": 900, "30m": 1800, "1h": 3600
}

def api_headers():
    key = os.getenv("OTCHARTS_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Не задан OTCHARTS_API_KEY. Добавьте ключ OTCharts в переменные окружения Render.")
    return {"Authorization": f"Bearer {key}", "Accept": "application/json"}

def provider_get(path, params=None, timeout=20):
    response = requests.get(BASE + path, headers=api_headers(), params=params, timeout=timeout)
    if response.status_code == 402:
        raise RuntimeError("OTCharts вернул 402 Payment Required: тариф или доступ ключа не открывает этот запрос.")
    if response.status_code in (401, 403):
        raise RuntimeError("OTCharts отклонил ключ или доступ к BinoDex. Проверьте ключ и выбранную площадку.")
    response.raise_for_status()
    return response.json()

@app.get("/")
def index():
    return send_from_directory("static", "index.html")

@app.get("/health")
def health():
    return jsonify({"ok": True, "service": "QUANTUM AI BinoDex"})

@app.get("/api/status")
def status():
    configured = bool(os.getenv("OTCHARTS_API_KEY", "").strip())
    result = {"service": "QUANTUM AI BinoDex", "venue": VENUE, "provider": "OTCharts", "key_configured": configured, "official_broker_api": False}
    if not configured:
        result["message"] = "Добавьте OTCHARTS_API_KEY в Render → Environment."
        return jsonify(result)
    try:
        data = provider_get("/v1/venues")
        venue = next((v for v in data.get("venues", []) if v.get("id") == VENUE), None)
        result["venue_access"] = bool(venue and venue.get("open"))
        result["message"] = "Подключение к BinoDex через OTCharts доступно." if result["venue_access"] else "Ключ действителен, но тариф не открывает BinoDex."
    except Exception as exc:
        result["message"] = str(exc)
    return jsonify(result)

@app.get("/api/usage")
def usage():
    try:
        return jsonify(provider_get("/v1/usage"))
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503

@app.get("/api/symbols")
def symbols():
    try:
        return jsonify(provider_get("/v1/symbols", {"venue": VENUE}))
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503

@app.get("/api/candles")
def candles():
    symbol = request.args.get("symbol", "").strip()
    tf = request.args.get("tf", "1m")
    limit = min(max(int(request.args.get("limit", 300)), 30), 1500)
    if not symbol:
        return jsonify({"error": "Выберите инструмент BinoDex."}), 400
    if tf not in TIMEFRAMES:
        return jsonify({"error": "Неподдерживаемый таймфрейм."}), 400
    if tf == "3s":
        return jsonify({"error": "3-секундные свечи строятся из live ticks, а не из исторических REST-свечей. Нажмите анализ при выбранном интервале 3s."}), 422
    try:
        data = provider_get("/v1/candles", {"venue": VENUE, "symbol": symbol, "tf": TIMEFRAMES[tf], "limit": limit})
        return jsonify(data)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503

@app.get("/api/stream")
def live_stream():
    symbol = request.args.get("symbol", "").strip()
    if not symbol:
        return jsonify({"error": "Выберите инструмент BinoDex."}), 400
    try:
        headers = api_headers()
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503

    def generate():
        try:
            with requests.get(
                BASE + "/v1/stream",
                headers=headers,
                params={"venue": VENUE, "symbol": symbol},
                stream=True,
                timeout=(15, None)
            ) as upstream:
                upstream.encoding = "utf-8"
                if upstream.status_code == 402:
                    yield 'event: provider_error\ndata: {"error":"Live stream недоступен на текущем тарифе OTCharts (HTTP 402)."}\n\n'
                    return
                if upstream.status_code in (401, 403):
                    yield 'event: provider_error\ndata: {"error":"Ключ отклонён или BinoDex не открыт для этого тарифа."}\n\n'
                    return
                if upstream.status_code >= 400:
                    yield 'event: provider_error\ndata: {"error":"Ошибка источника котировок: HTTP ' + str(upstream.status_code) + '."}\n\n'
                    return
                for line in upstream.iter_lines(decode_unicode=True):
                    if line is not None:
                        yield line + "\n"
        except Exception as exc:
            message = str(exc).replace('"', "'")
            yield 'event: provider_error\ndata: {"error":"' + message + '"}\n\n'

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )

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
        change = values[i] - values[i-1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    return 100.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)

@app.get("/api/signal")
def signal():
    symbol = request.args.get("symbol", "").strip()
    tf = request.args.get("tf", "1m")
    if not symbol:
        return jsonify({"error": "Выберите инструмент."}), 400
    if tf not in TIMEFRAMES or tf == "3s":
        return jsonify({"error": "Для анализа выберите таймфрейм от 5 секунд. Интервал 3s рассчитывается по live ticks."}), 422
    try:
        raw = provider_get("/v1/candles", {"venue": VENUE, "symbol": symbol, "tf": TIMEFRAMES[tf], "limit": 250})
        bars = raw.get("candles", [])
        closes = [float(x["close"]) for x in bars if "close" in x]
        if len(closes) < 60:
            return jsonify({"error": f"Недостаточно реальных свечей для анализа: {len(closes)} из 60."}), 422
        e9, e21, e50 = ema(closes, 9), ema(closes, 21), ema(closes, 50)
        rv = rsi(closes)
        momentum = closes[-1] - closes[-6]
        score = (1 if e9 > e21 else -1) + (1 if e21 > e50 else -1) + (1 if momentum > 0 else -1)
        score += 1 if rv is not None and 50 < rv < 70 else (-1 if rv is not None and 30 < rv < 50 else 0)
        direction = "BUY" if score >= 3 else ("SELL" if score <= -3 else "HOLD")
        return jsonify({
            "symbol": symbol, "timeframe": tf, "direction": direction,
            "score": score, "max_score": 4, "price": closes[-1],
            "rsi": round(rv, 2) if rv is not None else None,
            "ema9": round(e9, 8), "ema21": round(e21, 8), "ema50": round(e50, 8),
            "bars_used": len(closes), "source": "BinoDex via OTCharts",
            "note": "Сигнал рассчитан по фактическим свечам; результат не гарантирует исход сделки."
        })
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503

@app.errorhandler(404)
def not_found(_):
    return jsonify({"error": "Not found"}), 404

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "10000")))
