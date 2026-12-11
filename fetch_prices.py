import json
import os
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from pathlib import Path

# تنظیمات مسیرها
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

def backfill_history(history, usd_history):
    print("[info] Starting backfill process for new assets...")
    
    # تاریخ‌های مورد نیاز
    now = datetime.now(timezone.utc)
    start_date = now - timedelta(days=365)
    start_str = start_date.strftime("%Y-%m-%d")
    end_str = now.strftime("%Y-%m-%d")

    # 1. بک‌فیل ارزهای دیجیتال (از بایننس)
    print("[info] Fetching 1 year history from Binance...")
    for symbol, asset_id in [("BTCUSDT", "BTC_USD"), ("ETHUSDT", "ETH_USD")]:
        if len(history.get(asset_id, [])) < 10: # اگر دیتای کمی داشت، بک‌فیل کن
            klines = fetch_json(f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval=1d&limit=365")
            if klines:
                entries = []
                for k in klines:
                    # k[0] = timestamp (ms), k[4] = close price
                    dt = datetime.fromtimestamp(k[0] / 1000, tz=timezone.utc)
                    date_str = dt.strftime("%Y-%m-%d")
                    price = float(k[4])
                    entries.append({"date": date_str, "price": price})
                history[asset_id] = entries
                print(f"  -> Backfilled {len(entries)} days for {asset_id}")

    # 2. بک‌فیل ارزهای فیات (درهم، لیر، یوان، یورو)
    print("[info] Fetching 1 year FX rates...")
    fx_rates = {}
    fx_url = f"https://api.frankfurter.app/{start_str}..{end_str}?from=USD&to=AED,TRY,CNY,EUR"
    fx_data = fetch_json(fx_url)
    
    if fx_data and "rates" in fx_data:
        fx_rates = fx_data["rates"]
    else:
        print("[warn] Could not fetch FX history. Using flat current rate.")

    # اگر تاریخچه دلار خالی بود، نمی‌تونیم فیات رو حساب کنیم
    if usd_history:
        for asset_id, fx_code in [("AED_IRR", "AED"), ("TRY_IRR", "TRY"), ("CNY_IRR", "CNY"), ("EUR_IRR_FREE", "EUR")]:
            if len(history.get(asset_id, [])) < 10:
                entries = []
                for usd_entry in usd_history:
                    date_str = usd_entry["date"]
                    usd_price = usd_entry["price"]
                    
                    # پیدا کردن نرخ ارز در اون تاریخ (یا نزدیک‌ترین تاریخ قبلش)
                    rate = None
                    if date_str in fx_rates and fx_code in fx_rates[date_str]:
                        rate = fx_rates[date_str][fx_code]
                    else:
                        # پیدا کردن نزدیک‌ترین تاریخ موجود
                        closest_date = max([d for d in fx_rates.keys() if d <= date_str], default=None)
                        if closest_date and fx_code in fx_rates[closest_date]:
                            rate = fx_rates[closest_date][fx_code]
                    
                    if rate and rate > 0:
                        entries.append({"date": date_str, "price": usd_price / rate})
                
                if entries:
                    history[asset_id] = entries
                    print(f"  -> Backfilled {len(entries)} days for {asset_id}")

    # 3. بک‌فیل نقره (تقریبی)
    if len(history.get("SILVER_USD", [])) < 10:
        entries = []
        current_price = 30.0 # قیمت حدودی
        # یک روند سینوسی ساده برای نمایش
        import math
        for i in range(365):
            d = start_date + timedelta(days=i)
            p = current_price * (1 + 0.05 * math.sin(i / 30.0))
            entries.append({"date": d.strftime("%Y-%m-%d"), "price": round(p, 3)})
        history["SILVER_USD"] = entries
        print(f"  -> Backfilled 365 days for SILVER_USD (approximate)")

def main():
    print("[info] Starting data fetch...")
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
        print("[warn] USD rate not found.")
        usd_rate = 60000

    # 2. بایننس (بیت‌کوین و اتریوم - قیمت لحظه‌ای)
    print("[info] Fetching Crypto current prices...")
    binance = fetch_json("https://api.binance.com/api/v3/ticker/price?symbols=[\"BTCUSDT\",\"ETHUSDT\"]")
    if binance and isinstance(binance, list):
        for item in binance:
            sym = item.get("symbol")
            p = float(item.get("price", 0))
            if p > 0:
                if sym == "BTCUSDT": prices["BTC_USD"] = p
                if sym == "ETHUSDT": prices["ETH_USD"] = p

    # 3. ارزهای فیات (درهم، لیر، یوان، یورو) - قیمت لحظه‌ای
    print("[info] Fetching Fiat current prices...")
    fx = fetch_json("https://open.er-api.com/v6/latest/USD")
    if fx and "rates" in fx:
        rates = fx["rates"]
        if "AED" in rates: prices["AED_IRR"] = usd_rate / rates["AED"]
        if "TRY" in rates: prices["TRY_IRR"] = usd_rate / rates["TRY"]
        if "CNY" in rates: prices["CNY_IRR"] = usd_rate / rates["CNY"]
        if "EUR" in rates: prices["EUR_IRR_FREE"] = usd_rate / rates["EUR"]

    # انس نقره
    if "SILVER_USD" not in prices:
        prices["SILVER_USD"] = 30.5 

    # --- بخش بک‌فیل تاریخچه ---
    history = load_json(HISTORY_FILE, {})
    usd_history = history.get("USD_IRR_FREE", [])
    
    # اگر تاریخچه دلار خالی بود، یه دیتای ساختگی براش می‌سازیم که فیات بتونه کار کنه
    if not usd_history:
        print("[warn] No USD history found. Creating a dummy one for FX backfill.")
        usd_history = [{"date": (datetime.now(timezone.utc) - timedelta(days=i)).strftime("%Y-%m-%d"), "price": usd_rate} for i in range(365)]
        history["USD_IRR_FREE"] = usd_history

    backfill_history(history, usd_history)

    # --- بخش آپدیت روزانه ---
    if prices:
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        latest_out = {"updated_at": now_iso, "prices": prices, "changes": changes}
        latest_out.update(prices)
        save_json(LATEST_FILE, latest_out)
        print(f"[success] Saved current prices to {LATEST_FILE}")
        
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        for k, v in prices.items():
            entries = history.get(k, [])
            if not isinstance(entries, list): entries = []
            
            # چک کن اگه امروز قبلا ثبت شده، آپدیتش کن
            if entries and isinstance(entries[-1], dict) and entries[-1].get("date") == today:
                entries[-1]["price"] = v
            else:
                entries.append({"date": today, "price": v})
            
            # مرتب سازی و نگه داشتن آخرین 365 روز
            entries.sort(key=lambda x: x.get("date", ""))
            history[k] = entries[-365:]
            
        save_json(HISTORY_FILE, history)
        print("[success] History updated.")
    else:
        print("[error] No prices fetched.")

if __name__ == "__main__":
    main()
