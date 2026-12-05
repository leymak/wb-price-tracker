import json
from datetime import datetime
import os
from pathlib import Path
import re
import time
import urllib.request

DATA_FILE = Path("data.json")
PRICES_FILE = Path("prices.json")
CARD_API_URLS = [
    "https://card.wb.ru/cards/v2/detail?appType=1&curr=rub&dest=-1257786&nm={nm_id}",
    "https://card.wb.ru/cards/v1/detail?appType=1&curr=rub&dest=-1257786&nm={nm_id}",
]

TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()

MAIN_MENU_KB = {
    "keyboard": [
        [{"text": "➕ Добавить товар"}, {"text": "📦 Мои товары"}],
        [{"text": "❓ Помощь"}],
    ],
    "resize_keyboard": True,
}


def send_tg(method: str, payload: dict) -> dict | None:
    if not TG_BOT_TOKEN:
        print("[TG ERROR] TG_BOT_TOKEN is empty")
        return None
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/{method}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"[TG ERROR] {method}: {e}")
        return None


def extract_article_id(raw_text: str) -> int | None:
    match = re.search(r"(\d{5,12})", raw_text)
    if not match:
        return None
    return int(match.group(1))


def fetch_wb_price(nm_id: int) -> dict | None:
    for template in CARD_API_URLS:
        url = template.format(nm_id=nm_id)
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                "Accept": "*/*",
                "Origin": "https://www.wildberries.ru",
                "Referer": f"https://www.wildberries.ru/catalog/{nm_id}/detail.aspx",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            print(f"[WB ERROR] {nm_id}: {e}")
            continue

        products = payload.get("data", {}).get("products") or []
        if not products:
            continue
        prod = products[0]

        raw_price = None
        sizes = prod.get("sizes") or []
        for s in sizes:
            if isinstance(s, dict) and s.get("price"):
                raw_price = s["price"].get("product") or s["price"].get("total")
                if raw_price:
                    break
        if raw_price is None:
            raw_price = prod.get("salePriceU") or prod.get("priceU")

        price_val = round(float(raw_price) / 100, 2) if raw_price else None
        return {
            "id": nm_id,
            "name": prod.get("name", f"Артикул {nm_id}"),
            "price": price_val,
            "url": f"https://www.wildberries.ru/catalog/{nm_id}/detail.aspx",
        }
    return None


def send_user_items(chat_id: int, items: dict):
    if not items:
        send_tg(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": "Список пока пуст. Нажмите «➕ Добавить товар» внизу.",
                "reply_markup": MAIN_MENU_KB,
            },
        )
        return

    for k, v in items.items():
        target_str = f"{v['target']} ₽" if v.get("target") is not None else "не задана"
        inline_kb = {
            "inline_keyboard": [
                [{"text": "🗑 Удалить", "callback_data": f"del:{k}"}]
            ]
        }
        send_tg(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": f"📦 <b>{v['name']}</b>\nАртикул: {k}\nЦелевая цена: {target_str}\n<a href='{v['url']}'>Открыть на WB</a>",
                "parse_mode": "HTML",
                "reply_markup": inline_kb,
            },
        )


def handle_updates(users: dict, last_update_id: int) -> int:
    params = {"timeout": 5}
    if last_update_id:
        params["offset"] = last_update_id + 1

    updates_resp = send_tg("getUpdates", params)
    if not updates_resp or not updates_resp.get("ok"):
        return last_update_id

    results = updates_resp.get("result", [])
    print(f"[TG] Received {len(results)} updates")

    for u in results:
        upd_id = u.get("update_id", 0)
        if upd_id > last_update_id:
            last_update_id = upd_id

        if "callback_query" in u:
            cb = u["callback_query"]
            chat_id = cb["message"]["chat"]["id"]
            data = cb.get("data", "")

            if data.startswith("del:"):
                del_id = data.split(":", 1)[1]
                user_record = users.setdefault(str(chat_id), {})
                items = user_record.setdefault("items", {})
                if del_id in items:
                    del items[del_id]
                    send_tg(
                        "editMessageText",
                        {
                            "chat_id": chat_id,
                            "message_id": cb["message"]["message_id"],
                            "text": f"✅ Артикул {del_id} удалён из отслеживания.",
                        },
                    )
            elif data == "skip_target":
                user_record = users.setdefault(str(chat_id), {})
                draft = user_record.get("draft")
                if draft:
                    items = user_record.setdefault("items", {})
                    nm_key = str(draft["id"])
                    items[nm_key] = {
                        "name": draft["name"],
                        "target": None,
                        "url": draft["url"],
                        "last_notified": None,
                    }
                    user_record["state"] = None
                    user_record["draft"] = None
                    send_tg(
                        "editMessageText",
                        {
                            "chat_id": chat_id,
                            "message_id": cb["message"]["message_id"],
                            "text": f"✅ Добавлено: <b>{draft['name']}</b> (без порога цены).",
                            "parse_mode": "HTML",
                        },
                    )

            send_tg("answerCallbackQuery", {"callback_query_id": cb["id"]})
            continue

        if "message" in u and "text" in u["message"]:
            chat_id = u["message"]["chat"]["id"]
            text = u["message"]["text"].strip()
        else:
            continue

        user_record = users.setdefault(str(chat_id), {})
        items = user_record.setdefault("items", {})
        state = user_record.get("state")

        if text == "/start" or text == "❓ Помощь":
            user_record["state"] = None
            user_record["draft"] = None
            send_tg(
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": (
                        "👋 Привет! Я слежу за ценами на Wildberries.\n\n"
                        "• Нажмите <b>➕ Добавить товар</b> — и отправьте артикул (или ссылку на товар), а затем желаемую цену.\n"
                        "• Нажмите <b>📦 Мои товары</b> — чтобы посмотреть список и удалить лишнее кнопкой.\n\n"
                        "⏱ Проверка сообщений и цен проходит автоматически каждые ~15 минут."
                    ),
                    "parse_mode": "HTML",
                    "reply_markup": MAIN_MENU_KB,
                },
            )
        elif text == "➕ Добавить товар":
            user_record["state"] = "waiting_article"
            user_record["draft"] = None
            send_tg(
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": "Пришлите артикул товара Wildberries (только цифры) или ссылку на карточку товара:",
                    "reply_markup": MAIN_MENU_KB,
                },
            )
        elif text == "📦 Мои товары":
            user_record["state"] = None
            send_user_items(chat_id, items)
        elif state == "waiting_article":
            nm_id = extract_article_id(text)
            if not nm_id:
                send_tg(
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": "Не вижу артикул. Пришлите цифры артикула, например: <code>147274738</code>",
                        "parse_mode": "HTML",
                        "reply_markup": MAIN_MENU_KB,
                    },
                )
                continue

            wb_info = fetch_wb_price(nm_id)
            if not wb_info:
                send_tg(
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": f"Не удалось найти товар с артикулом <b>{nm_id}</b> на WB. Проверьте номер и отправьте снова:",
                        "parse_mode": "HTML",
                        "reply_markup": MAIN_MENU_KB,
                    },
                )
                continue

            user_record["draft"] = wb_info
            user_record["state"] = "waiting_target"
            price_line = (
                f"Текущая цена: <b>{wb_info['price']} ₽</b>"
                if wb_info["price"] is not None
                else "Товар сейчас не в наличии (цены нет)"
            )
            send_tg(
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": (
                        f"Нашёл: <b>{wb_info['name']}</b>\n"
                        f"{price_line}\n\n"
                        f"Введите целевую цену в рублях (например, <code>200</code>) или нажмите кнопку ниже:"
                    ),
                    "parse_mode": "HTML",
                    "reply_markup": {
                        "inline_keyboard": [
                            [{"text": "⏭ Не задавать порог", "callback_data": "skip_target"}]
                        ]
                    },
                },
            )
        elif state == "waiting_target":
            cleaned = text.replace(",", ".").replace("₽", "").strip()
            try:
                target_price = float(cleaned)
                if target_price <= 0:
                    raise ValueError()
            except ValueError:
                send_tg(
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": "Введите число больше нуля, например: <code>200</code>",
                        "parse_mode": "HTML",
                    },
                )
                continue

            draft = user_record.get("draft")
            if draft:
                nm_key = str(draft["id"])
                items[nm_key] = {
                    "name": draft["name"],
                    "target": target_price,
                    "url": draft["url"],
                    "last_notified": None,
                }
                user_record["state"] = None
                user_record["draft"] = None
                send_tg(
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": f"✅ Готово! Буду следить за <b>{draft['name']}</b> и пришлю сигнал при цене ≤ <b>{target_price} ₽</b>.",
                        "parse_mode": "HTML",
                        "reply_markup": MAIN_MENU_KB,
                    },
                )
        else:
            send_tg(
                "sendMessage",
                {
                    "chat_id": chat_id,
                    "text": "Используйте кнопки меню внизу экрана.",
                    "reply_markup": MAIN_MENU_KB,
                },
            )

    return last_update_id


def run_price_check(users: dict):
    all_art_ids = set()
    for u in users.values():
        for art_id in u.get("items", {}):
            all_art_ids.add(int(art_id))

    current_prices = {}
    for art_id in all_art_ids:
        info = fetch_wb_price(art_id)
        if info and info["price"] is not None:
            current_prices[str(art_id)] = info["price"]
            if PRICES_FILE.exists():
                try:
                    p_data = json.loads(PRICES_FILE.read_text(encoding="utf-8"))
                except Exception:
                    p_data = {"products": {}}
            else:
                p_data = {"products": {}}

            prod_entry = p_data["products"].setdefault(
                str(art_id), {"id": art_id, "name": info["name"], "history": []}
            )
            now_iso = datetime.now().strftime("%Y-%m-%d %H:%M")
            if not prod_entry["history"] or prod_entry["history"][-1]["price"] != info["price"]:
                prod_entry["history"].append({"date": now_iso, "price": info["price"]})

            PRICES_FILE.write_text(
                json.dumps(p_data, ensure_ascii=False, indent=2), encoding="utf-8"
            )

        time.sleep(1)

    for chat_id, u_info in users.items():
        items = u_info.get("items", {})
        for art_id, item_data in items.items():
            curr = current_prices.get(art_id)
            target = item_data.get("target")
            if curr is not None and target is not None and curr <= target:
                last_notified = item_data.get("last_notified")
                if last_notified != curr:
                    msg = (
                        f"🔥 <b>Цена упала!</b>\n\n"
                        f"{item_data['name']}\n"
                        f"Текущая цена: <b>{curr} ₽</b> (Цель: {target} ₽)\n"
                        f"<a href='{item_data['url']}'>Перейти на Wildberries</a>"
                    )
                    res = send_tg(
                        "sendMessage",
                        {
                            "chat_id": int(chat_id),
                            "text": msg,
                            "parse_mode": "HTML",
                        },
                    )
                    if res and res.get("ok"):
                        item_data["last_notified"] = curr


def main():
    if DATA_FILE.exists():
        try:
            data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {"users": {}, "last_update_id": 0}
    else:
        data = {"users": {}, "last_update_id": 0}

    users = data.get("users", {})
    last_update_id = data.get("last_update_id", 0)

    last_update_id = handle_updates(users, last_update_id)
    run_price_check(users)

    DATA_FILE.write_text(
        json.dumps(
            {"users": users, "last_update_id": last_update_id},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
