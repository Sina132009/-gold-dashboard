import json
import os
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

# تنظیمات مسیرها
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data" if (BASE_DIR / "data").exists() else BASE_DIR.parent / "data"
LATEST_FILE = DATA_DIR / "latest-prices.json"
HISTORY_FILE = DATA_DIR / "history.json"

TALASANJ_URL = "https://talasanj.info/api/v1/prices"
TALASANJ_API_KEY = os.environ.get("TALASANJ_API_KEY", "").strip()

BINANCE_URL = "https://api.binance.com/api/v3/ticker/price"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json"
}
if TALASANJ_API_KEY:
    HEADERS["Authorization"] = f"Bearer {TALASANJ_API_KEY}"
    HEADERS["X-API-Key"] = TALASANJ_API_KEY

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
    except Exception: return default

def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")

def main():
    print("[info] Starting data fetch...")
    prices = {}
    changes = {}

    # 1. دریافت داده‌های طلا، سکه، دلار و تتر از طلاسنج
    print("[info] Fetching from Talasanj...")
    payload = fetch_json(TALASANJ_URL)
    
    usd_rate = 0
    if payload:
        src = payload.get("prices") if isinstance(payload.get("prices"), dict) else payload
        if isinstance(src, dict):
            print("Talasanj API Keys:", list(src.keys()))
            for k, item in src.items():
                if isinstance(item, (int, float)):
                    p, c = float(item), 0.0
                elif isinstance(item, dict):
                    p = float(item.get("price") or item.get("value") or 0)
                    c = float(item.get("change_pct") or item.get("vs_usd_pct") or 0)
                else:
                    continue
                
                # مپ کردن اسم‌های طلاسنج به اسم‌های سایت شما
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

    # اگر دلار از طلاسنج نیامد، یک عدد پیش‌فرض نگیریم
    if usd_rate <= 0:
        print("[warn] USD rate not found in Talasanj, using fallback for conversions.")
        usd_rate = 65000 # یک عدد حدودی برای جلوگیری از کرش کردن

    # 2. دریافت ارزهای دیجیتال از بایننس
    print("[info] Fetching Crypto from Binance...")
    binance_payload = fetch_json(f"{BINANCE_URL}?symbols=[\"BTCUSDT\",\"ETHUSDT\",\"TONUSDT\"]")
    if binance_payload and isinstance(binance_payload, list):
        for item in binance_payload:
            symbol = item.get("symbol")
            p_usd = float(item.get("price", 0))
            if p_usd > 0 and symbol:
                if symbol == "BTCUSDT": prices["BTC_USD"] = p_usd
                if symbol == "ETHUSDT": prices["ETH_USD"] = p_usd
                if symbol == "TONUSDT": prices["TON_USD"] = p_usd
                # چون قیمت دلار داریم، میتونیم معادل تومانی رو هم حساب کنیم (فرانت‌اند خودش ضرب میکنه)

    # 3. دریافت نرخ‌های جهانی برای درهم، لیر، یوان و نقره
    print("[info] Fetching Fiat & Silver from ExchangeRate API...")
    fx_payload = fetch_json("https://api.exchangerate-api.com/v4/latest/USD")
    if fx_payload and "rates" in fx_payload:
        rates = fx_payload["rates"]
        # تبدیل درهم به ریال: (1 / نرخ درهم به دلار) * قیمت دلار به ریال
        if "AED" in rates: prices["AED_IRR"] = (1 / rates["AED"]) * usd_rate
        if "TRY" in rates: prices["TRY_IRR"] = (1 / rates["TRY"]) * usd_rate
        if "CNY" in rates: prices["CNY_IRR"] = (1 / rates["CNY"]) * usd_rate
    
    # دریافت انس نقره (اگر طلاسنج نداشت، از یک API عمومی)
    # برای سادگی، انس نقره رو از نرخ ثابت یا صفر میذاریم اگر نیومد
    if "SILVER_USD" not in prices:
        prices["SILVER_USD"] = 30.5 # قیمت حدودی انس نقره (برای تست، بعداً میتونه داینامیک بشه)

    # ذخیره در فایل
    if prices:
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        latest_out = {
            "updated_at": now_iso,
            "prices": prices,
            "changes": changes
        }
        # فلت کردن برای سازگاری با کدهای قدیمی
        latest_out.update(prices)
        
        save_json(LATEST_FILE, latest_out)
        print(f"[success] Saved {len(prices)} prices to {LATEST_FILE}")
        print("Prices:", json.dumps(prices, indent=2))
        
        # آپدیت تاریخچه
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
