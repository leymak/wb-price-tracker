import json
from datetime import datetime, timezone
from pathlib import Path
import time
import urllib.request

# Список артикулов (nmId) для отслеживания
ARTICLE_IDS = [
    169847231,  # замените на нужные артикулы WB
]

DATA_FILE = Path("prices.json")
CARD_API_URL = "https://card.wb.ru/cards/v2/detail?appType=1&curr=rub&dest=-1257786&nm={nm_id}"


def fetch_product_info(nm_id: int) -> dict | None:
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
        print(f"[WARN] Ошибка запроса для {nm_id}: {exc}")
        return None

    products = payload.get("data", {}).get("products", [])
    if not products:
        print(f"[WARN] Товар {nm_id} не найден в ответе")
        return None

    item = products[0]
    name = item.get("name", f"Артикул {nm_id}")
    brand = item.get("brand", "")

    # Цена может лежать в sizes[0].price.product или totalPrice
    price_raw = None
    sizes = item.get("sizes") or []
    if sizes and isinstance(sizes[0], dict):
        price_obj = sizes[0].get("price") or {}
        price_raw = price_obj.get("product") or price_obj.get("total")

    if price_raw is None:
        price_raw = item.get("salePriceU") or item.get("priceU")

    if price_raw is None:
        print(f"[WARN] Не удалось определить цену для {nm_id}")
        return None

    return {
        "name": name,
        "brand": brand,
        "price": round(float(price_raw) / 100, 2),
    }


def main() -> None:
    if DATA_FILE.exists():
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    else:
        data = {"products": {}}

    products_store = data.setdefault("products", {})
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    for nm_id in ARTICLE_IDS:
        key = str(nm_id)
        info = fetch_product_info(nm_id)
        if info:
            entry = products_store.setdefault(
                key,
                {
                    "id": nm_id,
                    "name": info["name"],
                    "brand": info["brand"],
                    "url": f"https://www.wildberries.ru/catalog/{nm_id}/detail.aspx",
                    "history": [],
                },
            )
            entry["name"] = info["name"]
            entry["brand"] = info["brand"]

            history = entry["history"]
            # Пишем точку, если истории еще нет или цена изменилась
            if not history or history[-1]["price"] != info["price"]:
                history.append({"date": now_iso, "price": info["price"]})
                print(f"[OK] {nm_id} ({info['name']}): {info['price']} ₽ ({now_iso})")
            else:
                print(f"[SKIP] {nm_id}: цена не изменилась ({info['price']} ₽)")

        time.sleep(1.5)

    DATA_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
