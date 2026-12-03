"""Розумна обробка пошукових запитів: виправлення помилок, розкладка клавіатури,
визначення наміру (напр. «Кола» -> напій vs «Кола Мармелад» -> желейні цукерки)
та опціональна інтеграція з Gemini API (якщо в .env задано GEMINI_API_KEY).
"""
import asyncio
import difflib
import json
import logging
import os
import re
from collections import OrderedDict

import aiohttp
from dotenv import load_dotenv

load_dotenv()

_CACHE: OrderedDict[str, dict] = OrderedDict()
_CACHE_MAX = 256

# Розкладка EN -> UK для випадково набраних слів латиницею (vjkjrj -> молоко)
_EN_TO_UK = str.maketrans(
    "qwertyuiop[]asdfghjkl;'zxcvbnm,.`QWERTYUIOP{}ASDFGHJKL:\"ZXCVBNM<>~",
    "йцукенгшщзхїфівапролджєячсмитьбю'ЙЦУКЕНГШЩЗХЇФІВАПРОЛДЖЄЯЧСМИТЬБЮ₴",
)

# Словник базових продуктових термінів і популярних брендів для автовиправлення помилок
_VOCAB = (
    "молоко", "кефір", "ряжанка", "сметана", "йогурт", "масло", "вершки", "сир", "сирок",
    "творог", "морозиво", "пломбір", "ескімо", "ріжок", "сорбет", "брикет",
    "хліб", "батон", "булка", "лаваш", "печиво", "вафлі", "пряники", "торт", "тістечко", "круасан",
    "шоколад", "цукерки", "мармелад", "желейки", "желейні", "жувальні", "зефір", "пастила", "льодяники", "карамель",
    "кола", "кока", "пепсі", "фанта", "спрайт", "швепс", "напій", "вода", "мінеральна", "лимонад",
    "сік", "нектар", "квас", "енергетик", "компот", "морс", "чай", "кава", "какао",
    "ковбаса", "сосиски", "сардельки", "шинка", "бекон", "курка", "філе", "свинина", "яловичина", "фарш",
    "риба", "лосось", "тунець", "оселедець", "креветки", "крабові", "палички",
    "яйця", "борошно", "цукор", "сіль", "олія", "оцет", "майонез", "кетчуп", "гірчиця", "соус",
    "макарони", "спагеті", "вермішель", "рис", "гречка", "вівсянка", "пшоно", "перловка", "горох", "квасоля",
    "картопля", "морква", "цибуля", "часник", "помідори", "огірки", "капуста", "перець", "яблука", "банани",
    "апельсини", "мандарини", "лимон", "виноград", "полуниця", "авокадо", "оливки",
    "чіпси", "сухарики", "попкорн", "горіхи", "арахіс", "мигдаль", "фісташки", "насіння",
    "пиво", "вино", "шампанське", "коньяк", "горілка", "віскі", "сидр",
    "корм", "туалетний", "папір", "серветки", "шампунь", "мило", "порошок", "підгузки",
    "рудь", "хрещатик", "ласка", "каштан", "магнат", "яготинське", "селянське", "галичина", "ферма", "молокія",
    "простонаше", "бурьонка", "рошен", "корона", "мілка", "снікерс", "марс", "твікс", "баунті", "нутелла",
    "нескафе", "якобс", "лавацца", "ліптон", "харібо", "троллі", "чупа", "живчик", "оболонь", "чернігівське",
    "лейс", "прінглс", "люкс", "віскас", "фелікс", "пуріна",
    "безлактозне", "ультрапастеризоване", "пастеризоване", "пряжене", "шоколадне", "ванільне",
    "полуничне", "класичний", "фруктовий", "газована", "негазована", "солодкий", "солоний",
)
_VOCAB_SET = set(_VOCAB)

_STOP_WORDS = {
    "і", "й", "та", "з", "із", "зі", "у", "в", "на", "до", "для", "без", "під", "про", "зі", "смаком",
    "хочу", "купити", "знайти", "шукаю", "якісь", "якийсь", "якусь", "дешевше", "ціна", "будь", "ласка",
}


def _damerau_dist(a: str, b: str) -> int:
    la, lb = len(a), len(b)
    if abs(la - lb) > 2:
        return 3
    d = [[0] * (lb + 1) for _ in range(la + 1)]
    for i in range(la + 1):
        d[i][0] = i
    for j in range(lb + 1):
        d[0][j] = j
    for i in range(1, la + 1):
        for j in range(1, lb + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[la][lb]


def _maybe_fix_layout(text: str) -> str:
    """Якщо запит набрано латиницею в укр. розкладці (напр. vjkjrj -> молоко), перекладає."""
    words = text.split()
    latin_only = [w for w in words if re.fullmatch(r"[a-zA-Z\[\];',.`<>:\"/{}]+", w)]
    if not latin_only or len(latin_only) != len(words):
        return text
    # Не чіпаємо відомі латинські бренди
    known_en = {"cola", "coca", "pepsi", "fanta", "sprite", "haribo", "trolli", "snickers",
                "mars", "twix", "bounty", "milka", "nutella", "nescafe", "jacobs", "lavazza",
                "lipton", "lays", "pringles", "whiskas", "felix", "purina", "danone", "activia",
                "red", "bull", "monster", "burn", "chupa", "chups", "schweppes", "oreo", "kinder"}
    if all(w.lower() in known_en for w in words):
        return text
    converted = text.translate(_EN_TO_UK)
    conv_tokens = converted.lower().split()
    # Приймаємо конвертацію лише якщо хоча б одне слово схоже на словник
    for t in conv_tokens:
        if t in _VOCAB_SET or difflib.get_close_matches(t, _VOCAB, n=1, cutoff=0.75):
            return converted
    return text


_PHONETIC = str.maketrans("аиїєґ", "оііег")


def _correct_token(tok: str) -> str:
    low = tok.lower()
    if (
        len(low) < 4
        or low in _VOCAB_SET
        or low in _STOP_WORDS
        or any(ch.isdigit() for ch in low)
        or re.fullmatch(r"[a-z\-]+", low)
    ):
        return tok

    # Шукаємо точну або близьку заміну в продуктовому словнику
    best_word, best_score = None, 0.0
    max_dist = 1 if len(low) <= 5 else 2
    low_ph = low.translate(_PHONETIC)
    for cand in _VOCAB:
        if abs(len(cand) - len(low)) > max_dist:
            continue
        dist = _damerau_dist(low, cand)
        if dist <= max_dist:
            bonus = 0.08 if low[0] == cand[0] else 0.0
            raw_r = difflib.SequenceMatcher(None, low, cand).ratio()
            ph_r = difflib.SequenceMatcher(None, low_ph, cand.translate(_PHONETIC)).ratio() * 0.94
            score = max(raw_r, ph_r) + bonus
            if score > best_score:
                best_score, best_word = score, cand
    if best_word and best_score >= 0.78:
        return best_word
    return tok


def fix_typos_and_clean(raw_query: str) -> tuple[str, bool]:
    """Виправляє розкладку, описки та прибирає розмовні слова на кшталт 'хочу купити'."""
    text = " ".join(raw_query.strip().split())
    text = _maybe_fix_layout(text)

    raw_tokens = re.findall(r"[a-zа-яіїєґ0-9'’\-\.%]+", text, flags=re.IGNORECASE)
    kept = []
    for tok in raw_tokens:
        low = tok.lower()
        if low in _STOP_WORDS and len(raw_tokens) > 1:
            continue
        kept.append(_correct_token(tok))

    if not kept:
        kept = raw_tokens or [text]
    corrected = " ".join(kept)
    changed = corrected.lower() != " ".join(raw_query.lower().split())
    return corrected, changed


def _heuristic_plan(raw_query: str) -> dict:
    corrected, was_corrected = fix_typos_and_clean(raw_query)
    low = corrected.lower()
    words = set(re.findall(r"[a-zа-яіїєґ0-9\-]+", low))

    has_cola = bool(words & {"кола", "кока", "cola", "coca-cola"})
    has_candy = any(
        any(low.find(stem) != -1 for stem in ("мармелад", "желей", "жувальн", "цукер", "желе", "льодяник", "карамел", "харібо", "haribo", "trolli", "драже"))
        for _ in (0,)
    )
    has_ice = "морозив" in low or "пломбір" in low or "ескімо" in low
    has_drink_mod = bool(words & {"напій", "газована", "вода", "лимонад", "пляшка", "банка", "0.5", "1л", "2л"})

    # 1. Цукерки / желейний мармелад зі смаком коли («Кола Мармелад», «желейки кола» тощо)
    if has_cola and has_candy:
        return {
            "raw": raw_query,
            "corrected": corrected,
            "was_corrected": was_corrected,
            "intent_label": "Цукерки та желейний мармелад зі смаком коли",
            "queries": ["мармелад кола", "цукерки желейні", "haribo cola", "цукерки кола"],
            "must_any": ["мармелад", "желей", "жувальн", "цукер", "haribo", "харібо", "trolli", "yummi", "chupa"],
            "prefer": ["кола", "коли", "cola", "happy", "весел", "bottle", "пляшеч"],
            "exclude": ["напій", "газован", "сильногазован", "комбуча", "слабоалкогольн", "ром-кола", "бренді", "шоколад", "печиво"],
            "source": "nlp",
        }

    # 2. Чиста «Кола» (без слів цукерки/мармелад/морозиво) -> безалкогольний напій
    if has_cola and not has_candy and not has_ice:
        return {
            "raw": raw_query,
            "corrected": corrected,
            "was_corrected": True if was_corrected else False,
            "intent_label": "Безалкогольний напій кола",
            "queries": [corrected, "coca-cola", "cola"] if corrected != "кола" else ["coca-cola", "кола", "pepsi"],
            "must_any": [],
            "prefer": ["coca-cola", "напій", "газован", "zero", "pepsi", "cola"],
            "exclude": ["мармелад", "желей", "цукер", "жувальн", "морозиво", "шоколад", "колаген", "льодяник", "жуйк", "торт", "печиво"],
            "source": "nlp",
        }

    # 3. Просто мармелад / желейки
    if has_candy:
        queries = [corrected]
        if "мармелад" in low and "цукерки желейні" not in queries:
            queries.append("цукерки желейні")
        return {
            "raw": raw_query,
            "corrected": corrected,
            "was_corrected": was_corrected,
            "intent_label": "Мармелад і цукерки",
            "queries": queries[:4],
            "must_any": [],
            "prefer": ["мармелад", "желей", "жувальн", "цукер"],
            "exclude": ["напій", "шоколад", "печиво"] if "шоколад" not in low and "печив" not in low else [],
            "source": "nlp",
        }

    # 4. Сир -> відсіваємо чіпси/сухарики/попкорн зі смаком сиру
    if words == {"сир"} or ("сир" in words and not (words & {"чіпси", "чипси", "сухарики", "попкорн", "соус", "піца"})):
        return {
            "raw": raw_query,
            "corrected": corrected,
            "was_corrected": was_corrected,
            "intent_label": "Сир (молочний продукт)",
            "queries": [corrected],
            "must_any": [],
            "prefer": ["сир"],
            "exclude": ["чіпси", "чипси", "lays", "pringles", "сухарик", "попкорн", "соус", "кетчуп", "піца", "локшина", "корм", "котяч"],
            "source": "nlp",
        }

    # 5. Кава -> відсіваємо цукерки/морозиво зі смаком кави
    if "кава" in words and not (words & {"цукерки", "морозиво", "йогурт", "сирок", "торт"}):
        return {
            "raw": raw_query,
            "corrected": corrected,
            "was_corrected": was_corrected,
            "intent_label": "Кава",
            "queries": [corrected],
            "must_any": [],
            "prefer": ["кава"],
            "exclude": ["цукер", "мармелад", "морозиво", "йогурт", "сирок", "корм"],
            "source": "nlp",
        }

    # 6. Молоко -> відсіваємо круасани/печиво/косметику зі смаком молока
    if "молоко" in words and not (words & {"згущене", "шоколад", "круасан", "печиво"}):
        return {
            "raw": raw_query,
            "corrected": corrected,
            "was_corrected": was_corrected,
            "intent_label": "Молоко",
            "queries": [corrected],
            "must_any": ["молок"],
            "prefer": ["пастериз", "ультрапастериз", "питне", "2,5%", "2.5%"],
            "exclude": ["круасан", "печиво", "цукер", "шоколад", "торт", "батончик", "крем", "маска", "шампунь", "котяч", "корм"],
            "source": "nlp",
        }

    # 7. Хліб -> відсіваємо квас/хліборізки/сухарі
    if "хліб" in words and not (words & {"сухарі", "квас"}):
        return {
            "raw": raw_query,
            "corrected": corrected,
            "was_corrected": was_corrected,
            "intent_label": "Хліб та випічка",
            "queries": [corrected],
            "must_any": ["хліб", "батон", "тостов"],
            "prefer": ["хліб", "наріз", "батон"],
            "exclude": ["квас", "пиво", "горілка", "водка", "дошка", "хлібниц", "ніж", "тостер", "панірувальн", "сухар", "корм"],
            "source": "nlp",
        }

    # 8. Загальний запит (із виправленням помилок)
    # Для багатослівних назв («Чипси Люкс зі смаком сиру 170г») головне слово — перше:
    # інакше магазин знаходить за брендом «Люкс» соуси, сири й горілку.
    head_words = [w for w in re.findall(r"[a-zа-яіїєґ\-]+", low) if len(w) >= 3]
    queries = [corrected]
    must_any: list = []
    if len(head_words) >= 2:
        head = head_words[0]
        stem = head[:5] if len(head) > 5 else head
        must_any = [stem]
        if "чипс" in stem:
            must_any.append("чіпс")
        elif "чіпс" in stem:
            must_any.append("чипс")
        if head not in queries:
            queries.append(head)
    return {
        "raw": raw_query,
        "corrected": corrected,
        "was_corrected": was_corrected,
        "intent_label": "",
        "queries": queries,
        "must_any": must_any,
        "prefer": [w for w in words if len(w) >= 3],
        "exclude": ["корм", "котяч", "собач"] if not (words & {"корм", "кіт", "котячий", "собачий", "віскас", "фелікс", "пуріна"}) else [],
        "source": "nlp",
    }


async def _gemini_interpret(raw_query: str) -> dict | None:
    """Викликає Gemini REST API, якщо задано GEMINI_API_KEY у .env."""
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return None
    model = (os.getenv("GEMINI_MODEL") or "gemini-2.5-flash").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    prompt = (
        "Ти помічник пошуку продуктів в українських супермаркетах (Novus, АТБ, Сільпо, Фора).\n"
        f"Запит користувача: {json.dumps(raw_query, ensure_ascii=False)}\n"
        "Завдання:\n"
        "1. Виправ орфографічні помилки, описки або неправильну розкладку клавіатури.\n"
        "2. Визнач реальний намір користувача. Наприклад: «Кола» -> безалкогольний напій; "
        "«Кола мармелад» -> желейні цукерки/мармелад зі смаком коли (Haribo Happy Cola, Trolli Кола, Roshen Yummi Gummi тощо), НЕ газована вода!\n"
        "3. Поверни JSON із полями:\n"
        '{"corrected": "виправлений запит українською", '
        '"intent_label": "коротко українською що саме шукаємо (3-6 слів)", '
        '"queries": ["2-4 короткі пошукові фрази для API магазинів, укр або англ бренди"], '
        '"must_any": ["слова або основи слів, хоча б одне з яких має бути в назві товару, або []"], '
        '"prefer": ["слова для підняття вгору"], '
        '"exclude": ["основи слів-винятків, які точно не підходять"]}'
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 350,
            "responseMimeType": "application/json",
        },
    }
    try:
        timeout = aiohttp.ClientTimeout(total=5)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, params={"key": api_key}, json=payload) as resp:
                if resp.status != 200:
                    logging.warning("[GEMINI] HTTP %s", resp.status)
                    return None
                data = await resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(text)
        corrected = str(parsed.get("corrected") or raw_query).strip()
        queries = [str(q).strip() for q in (parsed.get("queries") or []) if str(q).strip()][:4]
        if not queries:
            queries = [corrected]
        return {
            "raw": raw_query,
            "corrected": corrected,
            "was_corrected": corrected.lower() != " ".join(raw_query.lower().split()),
            "intent_label": str(parsed.get("intent_label") or "").strip(),
            "queries": queries,
            "must_any": [str(x).lower().strip() for x in (parsed.get("must_any") or []) if str(x).strip()],
            "prefer": [str(x).lower().strip() for x in (parsed.get("prefer") or []) if str(x).strip()],
            "exclude": [str(x).lower().strip() for x in (parsed.get("exclude") or []) if str(x).strip()],
            "source": "gemini",
        }
    except Exception as e:
        logging.warning("[GEMINI] Fallback на локальний NLP: %s", e)
        return None


async def interpret_query(raw_query: str) -> dict:
    """Повертає план пошуку з кешем: Gemini API (якщо є ключ) або вбудований NLP."""
    key = " ".join(raw_query.lower().split())
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]

    plan = await _gemini_interpret(raw_query)
    if plan is None:
        plan = _heuristic_plan(raw_query)

    _CACHE[key] = plan
    if len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)
    return plan


def filter_and_rank(items: list[dict], plan: dict, name_key: str = "name", price_key: str = "price") -> list[dict]:
    """Відсіює нерелевантні товари за exclude/must_any і сортує за релевантністю + ціною."""
    if not items:
        return []

    excludes = plan.get("exclude") or []
    must_any = plan.get("must_any") or []
    prefers = plan.get("prefer") or []

    clean = []
    for it in items:
        if not isinstance(it, dict):
            continue
        title = str(it.get(name_key) or "").lower()
        if any(ex in title for ex in excludes):
            continue
        clean.append(it)

    # Якщо фільтр виключень зрізав усе — повертаємо вихідний список
    pool = clean if clean else items

    if must_any:
        strict = [it for it in pool if any(m in str(it.get(name_key) or "").lower() for m in must_any)]
        if strict:
            pool = strict
            if prefers:
                exact = [it for it in pool if any(p in str(it.get(name_key) or "").lower() for p in prefers)]
                if exact:
                    pool = exact

    def rank_key(it: dict):
        title = str(it.get(name_key) or "").lower()
        hits = sum(1 for p in prefers if p in title)
        must_hits = sum(1 for m in must_any if m in title)
        price = float(it.get(price_key) or 0)
        # Спочатку товари з найбільшою відповідністю наміру, потім дешевші
        return (-(hits * 2 + must_hits), price)

    return sorted(pool, key=rank_key)


def format_ai_hint(plan: dict) -> str:
    """Формує короткий зрозумілий рядок про те, як запит було оброблено."""
    parts = []
    if plan.get("was_corrected"):
        parts.append(f"виправлено на «{plan['corrected']}»")
    if plan.get("intent_label"):
        parts.append(plan["intent_label"])
    if not parts:
        return ""
    prefix = "🤖 AI:" if plan.get("source") == "gemini" else "🧠 Розумний пошук:"
    return f"{prefix} " + " · ".join(parts)
