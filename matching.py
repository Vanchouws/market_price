"""Зіставлення однакових товарів між різними мережами.

Назви в магазинах відрізняються («Морозиво ТМ Рудь Пломбір 450г» / «Рудь пломбір ванільний 450 г»),
тому порівнюємо не рядки, а ознаки: фасування, відсотки та значущі слова назви.
"""
import re

MARKETS = ("novus", "atb", "silpo", "fora")

_QTY_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(кг|гр|г|мл|л|шт)(?![a-zа-яіїєґ])", re.IGNORECASE)
_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?%|[a-zа-яіїєґ0-9]+(?:['’\-][a-zа-яіїєґ0-9]+)*")
_STOP = {
    "тм", "торгова", "марка", "для", "із", "зі", "та", "або", "без", "від", "по", "на", "під",
    "україна", "упаковка", "уп", "пакет", "ст", "ж/б", "пет", "скло", "шт", "ваг", "вагове",
}
_PRIVATE_LABELS = (
    {"своя", "лінія"},
    {"розум", "вибір"},
    {"премі"},
    {"повна", "чаша"},
)


def _quantity(name: str):
    """Повертає (тип, значення) у г / мл / шт або None. Вага й об'єм важливіші за штуки."""
    best = None
    for m in _QTY_RE.finditer(name.lower().replace(",", ".")):
        value = float(m.group(1))
        unit = m.group(2)
        if unit == "кг":
            cand = ("mass", value * 1000)
        elif unit in ("г", "гр"):
            cand = ("mass", value)
        elif unit == "л":
            cand = ("vol", value * 1000)
        elif unit == "мл":
            cand = ("vol", value)
        else:
            cand = ("cnt", value)
        if best is None or (best[0] == "cnt" and cand[0] != "cnt"):
            best = cand
    return best


def _is_query_word(token: str, qwords: list) -> bool:
    for q in qwords:
        if token == q or (len(token) == len(q) and len(q) >= 4 and token[:-1] == q[:-1]):
            return True
    return False


def features(name: str, qwords: list, size: str = "") -> dict:
    text = _QTY_RE.sub(" ", name.lower().replace("ё", "е").replace(",", "."))
    pct, words = set(), set()
    for tok in _TOKEN_RE.findall(text):
        if tok.endswith("%"):
            pct.add(tok)
            continue
        if tok in _STOP or tok.isdigit() or len(tok) < 2 or _is_query_word(tok, qwords):
            continue
        words.add(tok[:5])
    # фасування з окремого поля магазину надійніше, ніж з назви
    qty = _quantity(size) if size else None
    return {"qty": qty or _quantity(name), "pct": pct, "words": words}


def _private_tag(words: set) -> int:
    for idx, marker in enumerate(_PRIVATE_LABELS, start=1):
        if marker <= words:
            return idx
    return 0


def score(a: dict, b: dict) -> float:
    """0 — різні товари; (0..1] — схожість однакових."""
    if a["pct"] != b["pct"]:
        return 0.0
    if _private_tag(a["words"]) != _private_tag(b["words"]):
        return 0.0

    qa, qb = a["qty"], b["qty"]
    both_qty = qa is not None and qb is not None
    if both_qty:
        if qa[0] != qb[0] or abs(qa[1] - qb[1]) > 0.03 * max(qa[1], qb[1]):
            return 0.0

    wa, wb = a["words"], b["words"]
    if not wa and not wb:
        return 1.0 if both_qty else 0.0
    if not wa or not wb:
        return 0.0
    inter = wa & wb
    if not inter:
        return 0.0
    jaccard = len(inter) / len(wa | wb)
    subset = (wa <= wb or wb <= wa) and (len(inter) >= 2 or (both_qty and len(inter) == 1 and len(wa | wb) <= 2))
    threshold = 0.56 if both_qty else 0.75
    if jaccard >= threshold or (subset and both_qty):
        return jaccard + (0.2 if both_qty else 0.0)
    return 0.0


def group_products(results: dict, query: str) -> list:
    """results: {market: [{name, price, old_price, in_stock, url}, ...]} -> рядки порівняння."""
    qwords = [w for w in re.findall(r"[a-zа-яіїєґ0-9]+", query.lower()) if len(w) >= 4]
    rows = []

    for market in MARKETS:
        for item in results.get(market, []) or []:
            if not item.get("price"):
                continue
            feat = features(item["name"], qwords, item.get("size", ""))
            best_row, best_score = None, 0.0
            for row in rows:
                if market in row["cells"]:
                    continue
                s = max(score(feat, f) for f in row["feats"])
                if s > best_score:
                    best_row, best_score = row, s
            if best_row is None:
                rows.append({"title": item["name"], "cells": {market: item}, "feats": [feat]})
            else:
                best_row["cells"][market] = item
                best_row["feats"].append(feat)

    out = []
    for row in rows:
        prices = {m: it["price"] for m, it in row["cells"].items()}
        low, high = min(prices.values()), max(prices.values())
        best = [m for m, p in prices.items() if p == low] if len(prices) > 1 and low != high else []
        out.append({
            "title": row["title"],
            "cells": row["cells"],
            "count": len(prices),
            "best": best,
            "diff": round(high - low, 2) if best else 0,
            "min": low,
        })
    out.sort(key=lambda r: (-r["count"], r["min"]))
    return out
