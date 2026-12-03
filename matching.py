"""Зіставлення однакових товарів між різними мережами.

Назви в магазинах відрізняються («Морозиво ТМ Рудь Пломбір 450г» / «Рудь пломбір ванільний 450 г»),
тому порівнюємо не рядки, а ознаки: фасування, відсотки та значущі слова назви.
"""
import re

MARKETS = ("novus", "atb", "silpo", "fora")

_MULTI_QTY_RE1 = re.compile(r"(\d+)\s*(?:ф/п|шт|пак)?\s*[*×хx]\s*(\d+(?:[.,]\d+)?)\s*(кг|гр|г|мл|л)(?![a-zа-яіїєґ])", re.IGNORECASE)
_MULTI_QTY_RE2 = re.compile(r"(\d+(?:[.,]\d+)?)\s*(кг|гр|г|мл|л)\s*[*×хx]\s*(\d+)(?![a-zа-яіїєґ])", re.IGNORECASE)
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


def _to_base_qty(value: float, unit: str) -> tuple[str, float]:
    if unit == "кг":
        return ("mass", value * 1000)
    if unit in ("г", "гр"):
        return ("mass", value)
    if unit == "л":
        return ("vol", value * 1000)
    if unit == "мл":
        return ("vol", value)
    return ("cnt", value)


def _quantity(name: str):
    """Повертає (тип, значення) у г / мл / шт або None. Вага й об'єм важливіші за штуки."""
    norm = name.lower().replace(",", ".")
    for rx, swap in ((_MULTI_QTY_RE1, False), (_MULTI_QTY_RE2, True)):
        m = rx.search(norm)
        if m:
            count = float(m.group(3 if swap else 1))
            unit_val = float(m.group(1 if swap else 2))
            unit = m.group(2 if swap else 3)
            if 1 <= count <= 100:
                kind, base = _to_base_qty(unit_val, unit)
                return (kind, round(base * count, 2))

    best = None
    for m in _QTY_RE.finditer(norm):
        cand = _to_base_qty(float(m.group(1)), m.group(2))
        if best is None or (best[0] == "cnt" and cand[0] != "cnt"):
            best = cand
    return best


def format_qty(qty: tuple[str, float] | None) -> tuple[str, str]:
    """Повертає (size_key, size_label), наприклад ('vol:500', '0.5 л') або ('mass:100', '100 г')."""
    if not qty:
        return "", ""
    kind, raw_val = qty
    val = round(float(raw_val), 2)
    if val <= 0:
        return "", ""
    if kind == "vol":
        key = f"vol:{int(round(val)) if abs(val - round(val)) < 0.05 else f'{val:g}'}"
        if val >= 1000 or val in (330, 500, 750):
            return key, f"{round(val / 1000, 3):g} л"
        return key, f"{val:g} мл"
    if kind == "mass":
        key = f"mass:{int(round(val)) if abs(val - round(val)) < 0.05 else f'{val:g}'}"
        if val >= 1000:
            return key, f"{round(val / 1000, 3):g} кг"
        return key, f"{val:g} г"
    key = f"cnt:{int(round(val))}"
    return key, f"{val:g} шт"


def extract_size_info(name: str, size: str = "") -> tuple[str, str, tuple[str, float] | None]:
    """Витягує нормалізований (size_key, size_label, raw_qty) із поля size або назви товару."""
    qty = (_quantity(size) if size else None) or _quantity(name)
    key, label = format_qty(qty)
    return key, label, qty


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
        size_keys = sorted({it["size_key"] for it in row["cells"].values() if it.get("size_key")})
        image = ""
        for m_pref in ("silpo", "fora", "novus", "atb"):
            cand = row["cells"].get(m_pref)
            if cand and cand.get("image"):
                image = cand["image"]
                break
        out.append({
            "title": row["title"],
            "cells": row["cells"],
            "count": len(prices),
            "best": best,
            "diff": round(high - low, 2) if best else 0,
            "min": low,
            "size_keys": size_keys,
            "image": image,
        })
    out.sort(key=lambda r: (-r["count"], r["min"]))
    return out


def collect_size_facets(results: dict) -> list[dict]:
    """Повертає відсортований список усіх знайдених об'ємів/ваг для чекбокс-фільтрації."""
    order_kind = {"vol": 0, "mass": 1, "cnt": 2}
    facets: dict[str, dict] = {}
    for items in results.values():
        for it in items or []:
            key = it.get("size_key")
            label = it.get("size_label")
            if not key or not label:
                continue
            if key not in facets:
                kind, _, num = key.partition(":")
                try:
                    val = float(num)
                except ValueError:
                    val = 0.0
                facets[key] = {"key": key, "label": label, "count": 0, "_sort": (order_kind.get(kind, 9), val)}
            facets[key]["count"] += 1

    sorted_facets = sorted(facets.values(), key=lambda x: x["_sort"])
    return [{"key": f["key"], "label": f["label"], "count": f["count"]} for f in sorted_facets]
