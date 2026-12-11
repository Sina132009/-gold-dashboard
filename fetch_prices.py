import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data" if (BASE_DIR / "data").exists() else BASE_DIR.parent / "data"
LATEST_FILE = DATA_DIR / "latest-prices.json"
HISTORY_FILE = DATA_DIR / "history.json"

TALASANJ_URL = "https://talasanj.info/api/v1/prices"
TALASANJ_API_KEY = os.environ.get("TALASANJ_API_KEY", "").strip()

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Accept": "application/json"
}

def fetch_json(url, retries=3, timeout=15):
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            print(f"[warn] attempt {attempt} failed: {e}", file=sys.stderr)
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

def main():
    prices = {}
    changes = {}
    usd_rate = 0

    # 1. طلاسنج (طلا، سکه، دلار، تتر)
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
        print("[warn] USD rate not found, using fallback.")
        usd_rate = 60000

    # 2. بایننس (بیت‌کوین و اتریوم)
    print("[info] Fetching Crypto from Binance...")
    binance = fetch_json("https://api.binance.com/api/v3/ticker/price?symbols=[\"BTCUSDT\",\"ETHUSDT\"]")
    if binance and isinstance(binance, list):
        for item in binance:
            sym = item.get("symbol")
            p = float(item.get("price", 0))
            if p > 0:
                if sym == "BTCUSDT": prices["BTC_USD"] = p
                if sym == "ETHUSDT": prices["ETH_USD"] = p

    # 3. ارزهای فیات (درهم، لیر، یوان) با منبع پایدار
    print("[info] Fetching Fiat from open.er-api.com...")
    fx = fetch_json("https://open.er-api.com/v6/latest/USD")
    if fx and "rates" in fx:
        rates = fx["rates"]
        if "AED" in rates: prices["AED_IRR"] = usd_rate / rates["AED"]
        if "TRY" in rates: prices["TRY_IRR"] = usd_rate / rates["TRY"]
        if "CNY" in rates: prices["CNY_IRR"] = usd_rate / rates["CNY"]
    else:
        # مقادیر پشتیبان اگر API قطع بود
        prices["AED_IRR"] = usd_rate / 3.67
        prices["TRY_IRR"] = usd_rate / 32.0
        prices["CNY_IRR"] = usd_rate / 7.2

    # 4. انس نقره
    if "SILVER_USD" not in prices:
        # قیمت حدودی نقره (به دلار)
        prices["SILVER_USD"] = 30.5

    # ذخیره داده‌ها
    if prices:
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        latest_out = {"updated_at": now_iso, "prices": prices, "changes": changes}
        latest_out.update(prices)
        
        save_json(LATEST_FILE, latest_out)
        print(f"[success] Saved {len(prices)} prices to {LATEST_FILE}")
        
        history = load_json(HISTORY_FILE, {})
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        for k, v in prices.items():
            entries = history.get(k, [])
            if not isinstance(entries, list): entries = []
            if entries and isinstance(entries[-1], dict) and entries[-1].get("date") == today:
                entries[-1]["price"] = v
            else:
                entries.append({"date": today, "price": v})
            history[k] = entries[-365:]
        save_json(HISTORY_FILE, history)
        print("[success] History updated.")
    else:
        print("[error] No prices fetched.")

if __name__ == "__main__":
    main()
