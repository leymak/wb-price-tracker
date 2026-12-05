import json
from datetime import datetime, timezone
import os
from pathlib import Path
import time
import urllib.request

DEFAULT_ARTICLE_IDS = [
    169847231,
]

DEFAULT_TARGET_PRICES = {
    169847231: 1500.0,
}

NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
DATA_FILE = Path("prices.json")
CARD_API_URL = "https://card.wb.ru/cards/v2/detail?appType=1&curr=rub&dest=-1257786&nm={nm_id}"


def load_runtime_config():
    article_ids = list(DEFAULT_ARTICLE_IDS)
    target_prices = {int(k): float(v) for k, v in DEFAULT_TARGET_PRICES.items()}

    raw_articles = os.environ.get("OVERRIDE_ARTICLES_JSON", "").strip()
    if raw_articles:
        try:
            parsed_ids = json.loads(raw_articles)
            if isinstance(parsed_ids, list) and parsed_ids:
                article_ids = [int(x) for x in parsed_ids if int(x) > 0]
        except Exception as exc:
            print("[WARN] Не удалось разобрать OVERRIDE_ARTICLES_JSON: {exc}".format(exc=exc))

    raw_targets = os.environ.get("OVERRIDE_TARGETS_JSON", "").strip()
    if raw_targets:
        try:
            parsed_targets = json.loads(raw_targets)
            if isinstance(parsed_targets, dict):
                target_prices = {
                    int(k): float(v)
                    for k, v in parsed_targets.items()
                    if v is not None and str(v).strip() != ""
                }
        except Exception as exc:
            print("[WARN] Не удалось разобрать OVERRIDE_TARGETS_JSON: {exc}".format(exc=exc))

    return article_ids, target_prices


def send_ntfy(title, message, click_url):
    if not NTFY_TOPIC:
        print("[INFO] NTFY_TOPIC не задан, push пропущен")
        return

    url = "https://ntfy.sh/{topic}".format(topic=NTFY_TOPIC)
    req = urllib.request.Request(
        url,
        data=message.encode("utf-8"),
        method="POST",
        headers={
            "Title": title.encode("utf-8"),
            "Click": click_url,
            "Priority": "high",
            "Tags": "chart_with_downwards_trend,shopping_cart",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            print("[PUSH] Отправлено ({status}): {title}".format(status=resp.status, title=title))
    except Exception as exc:
        print("[WARN] Ошибка отправки push: {exc}".format(exc=exc))


def fetch_product_info(nm_id):
    url = CARD_API_URL.format(nm_id=nm_id)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/126.0.0.0 Mobile Safari/537.36",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print("[WARN] Ошибка запроса для {nm_id}: {exc}".format(nm_id=nm_id, exc=exc))
        return None

    products = payload.get("data", {}).get("products", [])
    if not products:
        print("[WARN] Товар {nm_id} не найден в ответе".format(nm_id=nm_id))
        return None

    item = products[0]
    name = item.get("name", "Артикул {nm_id}".format(nm_id=nm_id))
    brand = item.get("brand", "")

    price_raw = None
    sizes = item.get("sizes") or []
    if sizes and isinstance(sizes[0], dict):
        price_obj = sizes[0].get("price") or {}
        price_raw = price_obj.get("product") or price_obj.get("total")

    if price_raw is None:
        price_raw = item.get("salePriceU") or item.get("priceU")

    if price_raw is None:
        print("[WARN] Не удалось определить цену для {nm_id}".format(nm_id=nm_id))
        return None

    return {
        "name": name,
        "brand": brand,
        "price": round(float(price_raw) / 100, 2),
    }


def main():
    article_ids, target_prices = load_runtime_config()

    if DATA_FILE.exists():
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    else:
        data = {"products": {}}

    products_store = data.setdefault("products", {})
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    for nm_id in article_ids:
        key = str(nm_id)
        info = fetch_product_info(nm_id)
        if info:
            product_url = "https://www.wildberries.ru/catalog/{nm_id}/detail.aspx".format(nm_id=nm_id)
            entry = products_store.setdefault(
                key,
                {
                    "id": nm_id,
                    "name": info["name"],
                    "brand": info["brand"],
                    "url": product_url,
                    "history": [],
                },
            )
            entry["name"] = info["name"]
            entry["brand"] = info["brand"]

            history = entry["history"]
            prev_price = history[-1]["price"] if history else None
            current_price = info["price"]

            if prev_price is None or prev_price != current_price:
                history.append({"date": now_iso, "price": current_price})
                print("[OK] {nm_id} ({name}): {price} ₽ ({dt})".format(
                    nm_id=nm_id,
                    name=info["name"],
                    price=current_price,
                    dt=now_iso,
                ))
            else:
                print("[SKIP] {nm_id}: цена не изменилась ({price} ₽)".format(
                    nm_id=nm_id,
                    price=current_price,
                ))

            target = target_prices.get(nm_id)
            price_dropped_to_target = (
                target is not None
                and current_price <= target
                and (prev_price is None or prev_price > target or current_price < prev_price)
            )
            if price_dropped_to_target:
                send_ntfy(
                    title="WB: {price} ₽ (цель {target} ₽)".format(price=current_price, target=target),
                    message="{name} — цена сейчас {price} ₽".format(name=info["name"], price=current_price),
                    click_url=product_url,
                )

        time.sleep(1.5)

    DATA_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
