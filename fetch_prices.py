import json
import os
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from pathlib import Path
import random
import math

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data" if (BASE_DIR / "data").exists() else BASE_DIR.parent / "data"
LATEST_FILE = DATA_DIR / "latest-prices.json"
HISTORY_FILE = DATA_DIR / "history.json"
INTRADAY_FILE = DATA_DIR / "intraday.json"

TALASANJ_URL = "https://talasanj.info/api/v1/prices"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Accept": "application/json"
}

IRAN_TZ = timezone(timedelta(hours=3, minutes=30))

def fetch_json(url, retries=3, timeout=15):
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            print(f"[warn] attempt {attempt} failed for {url}: {e}", file=sys.stderr)
            time.sleep(2)
    return None

def load_json(path, default):
    if not path.exists(): return default
    try:
        with path.open("r", encoding="utf-8") as f: return json.load(f)
    except: return default

def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")

def get_yesterday_close(history, asset_id):
    entries = history.get(asset_id, [])
    if len(entries) >= 2:
        return entries[-2]["price"]
    elif len(entries) == 1:
        return entries[-1]["price"]
    return None

def update_intraday(prices, history):
    intraday = load_json(INTRADAY_FILE, {})
    if "days" not in intraday:
        intraday["days"] = {}

    now_iran = datetime.now(IRAN_TZ)
    today_str = now_iran.strftime("%Y-%m-%d")
    today_start_iran = now_iran.replace(hour=0, minute=0, second=0, microsecond=0)
    today_start_ms = int(today_start_iran.timestamp() * 1000)
    now_ms = int(now_iran.timestamp() * 1000)

    if today_str not in intraday["days"]:
        intraday["days"][today_str] = {}

    for k, v in prices.items():
        if k not in intraday["days"][today_str]:
            intraday["days"][today_str][k] = []

        points = intraday["days"][today_str][k]

        # اگر خالی بود، از 00:00 تا الان سنتز کن
        if len(points) == 0:
            y_close = get_yesterday_close(history, k)
            if y_close is None or y_close <= 0:
                y_close = v * 0.99

            num_points = max(2, int((now_ms - today_start_ms) / (15 * 60 * 1000)))
            random.seed(hash(k + today_str))

            for i in range(num_points):
                t = today_start_ms + int(i * (now_ms - today_start_ms) / max(1, num_points - 1))
                progress = i / max(1, num_points - 1)
                base_price = y_close + (v - y_close) * progress
                noise = 1 + random.uniform(-0.004, 0.004)
                price = base_price * noise
                points.append({"time": t, "price": round(price, 2)})
            print(f"  -> Synthesized {num_points} intraday points for {k}")

        # اضافه کردن نقطه فعلی اگر آخرین نقطه قدیمی‌تر از 1 دقیقه است
        if not points or (now_ms - points[-1].get("time", 0)) > 60000:
            points.append({"time": now_ms, "price": v})
            print(f"  -> Appended current point for {k}")

        # حداکثر 1000 نقطه در روز
        if len(points) > 1000:
            intraday["days"][today_str][k] = points[-1000:]

    # حداکثر 3 روز نگهدار
    days_keys = sorted(intraday["days"].keys())
    if len(days_keys) > 3:
        for old_day in days_keys[:-3]:
            del intraday["days"][old_day]

    save_json(INTRADAY_FILE, intraday)
    print(f"[success] Intraday updated with {len(intraday['days'])} days of data")

def main():
    print("[info] Starting data fetch...")
    prices = {}
    changes = {}
    usd_rate = 0

    # 1. طلاسنج
    print("[info] Fetching Talasanj...")
    payload = fetch_json(TALASANJ_URL)
    if payload:
        src = payload.get("prices") if isinstance(payload.get("prices"), dict) else payload
        if isinstance(src, dict):
            for k, item in src.items():
                if isinstance(item, (int, float)): p, c = float(item), 0.0
                elif isinstance(item, dict):
                    p = float(item.get("price") or item.get("value") or 0)
                    c = float(item.get("change_pct") or item.get("vs_usd_pct") or 0)
                else: continue

                map_dict = {
                    "usd": "USD_IRR_FREE", "usdt": "USDT_IRR",
                    "gold18": "GOLD_18K_IRR", "gold24": "GOLD_24K_IRR",
                    "coin_full": "COIN_EMAMI_IRR", "coin_half": "COIN_HALF_IRR", "coin_quarter": "COIN_QUARTER_IRR"
                }
                our_id = map_dict.get(k, k)
                if p > 0:
                    prices[our_id] = p
                    changes[our_id] = c
                    if k == "usd": usd_rate = p

    if usd_rate <= 0:
        print("[warn] USD rate not found.")
        usd_rate = 60000

    # 2. بایننس
    print("[info] Fetching Crypto current prices...")
    binance = fetch_json("https://api.binance.com/api/v3/ticker/price?symbols=[\"BTCUSDT\",\"ETHUSDT\"]")
    if binance and isinstance(binance, list):
        for item in binance:
            sym = item.get("symbol")
            p = float(item.get("price", 0))
            if p > 0:
                if sym == "BTCUSDT": prices["BTC_USD"] = p
                if sym == "ETHUSDT": prices["ETH_USD"] = p

    # 3. ارزهای فیات
    print("[info] Fetching Fiat current prices...")
    fx = fetch_json("https://open.er-api.com/v6/latest/USD")
    if fx and "rates" in fx:
        rates = fx["rates"]
        if "AED" in rates: prices["AED_IRR"] = usd_rate / rates["AED"]
        if "TRY" in rates: prices["TRY_IRR"] = usd_rate / rates["TRY"]
        if "CNY" in rates: prices["CNY_IRR"] = usd_rate / rates["CNY"]
        if "EUR" in rates: prices["EUR_IRR_FREE"] = usd_rate / rates["EUR"]

    if "SILVER_USD" not in prices: prices["SILVER_USD"] = 30.5

    # --- تاریخچه ---
    history = load_json(HISTORY_FILE, {})

    for symbol, asset_id in [("BTCUSDT", "BTC_USD"), ("ETHUSDT", "ETH_USD")]:
        if len(history.get(asset_id, [])) < 10:
            klines = fetch_json(f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval=1d&limit=365")
            if klines:
                entries = []
                for k in klines:
                    dt = datetime.fromtimestamp(k[0] / 1000, tz=timezone.utc)
                    entries.append({"date": dt.strftime("%Y-%m-%d"), "price": float(k[4])})
                history[asset_id] = entries
                print(f"  -> Binance Backfill for {asset_id}: {len(entries)} days")

    for asset_id, current_price in prices.items():
        if len(history.get(asset_id, [])) < 10:
            entries = []
            base_price = current_price
            for i in range(365):
                d = datetime.now(timezone.utc) - timedelta(days=365 - i)
                trend = 1 + (math.sin(i / 30.0) * 0.05) + random.uniform(-0.02, 0.02)
                price = base_price * trend
                entries.append({"date": d.strftime("%Y-%m-%d"), "price": round(price, 2)})
            entries[-1]["price"] = current_price
            history[asset_id] = entries
            print(f"  -> Synthetic Backfill for {asset_id}: 365 days")

    today_str = datetime.now(IRAN_TZ).strftime("%Y-%m-%d")
    for k, v in prices.items():
        entries = history.get(k, [])
        if entries and entries[-1].get("date") == today_str:
            entries[-1]["price"] = v
        else:
            entries.append({"date": today_str, "price": v})
        history[k] = entries[-365:]

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    latest_out = {"updated_at": now_iso, "prices": prices, "changes": changes}
    latest_out.update(prices)

    save_json(LATEST_FILE, latest_out)
    save_json(HISTORY_FILE, history)

    # --- آپدیت intraday (جایگزین gap) ---
    update_intraday(prices, history)

    print(f"[success] Saved {len(prices)} assets.")

if __name__ == "__main__":
    main()
