#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fetch gold/currency prices from Talasanj API and update dashboard data files.
Saves:
  - data/latest-prices.json  (current snapshot + change percentages)
  - data/history.json        (daily history per item)
"""

import json
import os
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

API_URL = "https://talasanj.info/api/v1/prices"
API_KEY = os.environ.get("TALASANJ_API_KEY", "").strip()

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
LATEST_FILE = DATA_DIR / "latest-prices.json"
HISTORY_FILE = DATA_DIR / "history.json"

# Map Talasanj API IDs -> dashboard IDs
ID_MAP = {
    "usd": "usd",
    "usdt": "usdt",
    "gold18": "gold18",
    "gold_18k": "gold18",
    "gold24": "gold24",
    "gold_24k": "gold24",
    "coin_full": "coin_full",
    "coin": "coin_full",
    "coin_half": "coin_half",
    "coin_quarter": "coin_quarter",
    "ounce": "ounce",
    "gold_ounce": "ounce",
    "mesghal": "mesghal",
    "melted": "melted",
    "gold_melted": "melted",
}

EXPECTED_IDS = [
    "usd", "usdt", "gold18", "gold24",
    "coin_full", "coin_half", "coin_quarter",
    "ounce", "mesghal",
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; GoldDashboardBot/1.0)",
    "Accept": "application/json",
}
if API_KEY:
    HEADERS["Authorization"] = f"Bearer {API_KEY}"
    HEADERS["X-API-Key"] = API_KEY


def fetch_json(url, retries=3, timeout=30):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            last_err = f"HTTP {e.code}: {e.reason}"
            print(f"[warn] attempt {attempt}/{retries} failed: {last_err}", file=sys.stderr)
            if e.code in (401, 403):
                # auth issue, retrying won't help
                break
            time.sleep(2 * attempt)
        except Exception as e:
            last_err = str(e)
            print(f"[warn] attempt {attempt}/{retries} failed: {last_err}", file=sys.stderr)
            time.sleep(2 * attempt)
    raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def load_json(path, default):
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[warn] could not read {path}: {e}", file=sys.stderr)
        return default


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    tmp.replace(path)


def extract_price(item):
    """Return (price, change_pct) from a single API item. Returns (None, None) on failure."""
    if isinstance(item, (int, float)):
        return float(item), 0.0
    if not isinstance(item, dict):
        return None, None

    # price field
    price = item.get("price")
    if price is None:
        price = item.get("value")
    if price is None:
        price = item.get("p")
    try:
        price = float(price)
    except (TypeError, ValueError):
        return None, None

    # change field: USD uses change_pct, USDT uses vs_usd_pct
    change = item.get("change_pct")
    if change is None:
        change = item.get("vs_usd_pct")
    if change is None:
        change = item.get("change")
    if change is None:
        change = item.get("pct")
    try:
        change = float(change) if change is not None else 0.0
    except (TypeError, ValueError):
        change = 0.0

    return price, change


def pick_source(payload):
    """Extract the actual prices dict from API response."""
    if isinstance(payload, dict):
        # { "prices": { ... } }
        if isinstance(payload.get("prices"), dict):
            return payload["prices"]
        # { "data": { "prices": { ... } } }
        if isinstance(payload.get("data"), dict):
            inner = payload["data"]
            if isinstance(inner.get("prices"), dict):
                return inner["prices"]
            return inner
        # { "data": [ ... ] }
        if isinstance(payload.get("data"), list):
            out = {}
            for row in payload["data"]:
                if isinstance(row, dict) and "id" in row:
                    out[row["id"]] = row
            return out
        return payload
    if isinstance(payload, list):
        out = {}
        for row in payload:
            if isinstance(row, dict) and "id" in row:
                out[row["id"]] = row
        return out
    raise RuntimeError(f"Unexpected API payload type: {type(payload).__name__}")


def main():
    print(f"[info] fetching {API_URL}")
    payload = fetch_json(API_URL)
    src = pick_source(payload)

    prices = {}
    changes = {}

    for api_id, item in src.items():
        our_id = ID_MAP.get(api_id, api_id)
        price, change = extract_price(item)
        if price is None:
            continue
        prices[our_id] = price
        changes[our_id] = change

    if not prices:
        raise RuntimeError("No prices parsed from API response")

    missing = [i for i in EXPECTED_IDS if i not in prices]
    if missing:
        print(f"[warn] missing expected IDs from API: {missing}", file=sys.stderr)

    now = datetime.now(timezone.utc)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    # ---- latest-prices.json ----
    latest = load_json(LATEST_FILE, {})
    if not isinstance(latest, dict):
        latest = {}

    latest_out = dict(latest)
    latest_out["updated_at"] = now_iso
    # flat prices at root (backward compatibility with old index.html)
    for k, v in prices.items():
        latest_out[k] = v
    # nested structure for newer code
    latest_out["prices"] = dict(prices)
    latest_out["changes"] = dict(changes)

    save_json(LATEST_FILE, latest_out)
    print(f"[info] wrote {len(prices)} prices to {LATEST_FILE}")

    # ---- history.json ----
    history = load_json(HISTORY_FILE, {})
    if not isinstance(history, dict):
        history = {}
    today = now.strftime("%Y-%m-%d")

    for k, v in prices.items():
        entries = history.get(k)
        if not isinstance(entries, list):
            entries = []
        if entries and isinstance(entries[-1], dict) and entries[-1].get("date") == today:
            entries[-1]["price"] = v
        else:
            entries.append({"date": today, "price": v})
        # keep last 365 days
        if len(entries) > 365:
            entries = entries[-365:]
        history[k] = entries

    save_json(HISTORY_FILE, history)
    print(f"[info] updated history for {len(prices)} items")

    # summary
    usd = prices.get("usd")
    usdt = prices.get("usdt")
    print(f"[info] usd={usd} usdt={usdt} at {now_iso}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"[error] {e}", file=sys.stderr)
        sys.exit(1)
