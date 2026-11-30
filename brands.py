"""Shared brand aliases and query expansion for all parsers."""

BRAND_ALIASES = {
    "кола": ["кола", "coca-cola", "cola"],
    "кока": ["coca-cola"],
    "пепсі": ["пепсі", "pepsi"],
    "фанта": ["фанта", "fanta"],
    "спрайт": ["спрайт", "sprite"],
    "швепс": ["швепс", "schweppes"],
    "ред бул": ["red bull"],
    "монстр": ["monster"],
    "берн": ["burn"],
    "чіпси": ["чіпси", "чипси", "lays", "pringles", "люкс"],
    "чипси": ["чипси", "чіпси", "lays", "pringles", "люкс"],
    "лейс": ["lays"],
    "прінглс": ["pringles"],
    "попкорн": ["попкорн", "popcorn"],
    "снікерс": ["snickers"],
    "марс": ["mars"],
    "твікс": ["twix"],
    "баунті": ["bounty"],
    "мілка": ["milka"],
    "нутелла": ["nutella"],
    "нескафе": ["nescafe"],
    "якобс": ["jacobs"],
    "лавацца": ["lavazza"],
    "ліптон": ["lipton"],
    "данон": ["danone"],
    "активіа": ["activia"],
    "віскас": ["whiskas"],
    "фелікс": ["felix"],
    "пуріна": ["purina"],
}


def expand_queries(query: str) -> list[str]:
    q_lower = query.lower().strip()
    queries = [q_lower]
    words = q_lower.split()
    for key, aliases in BRAND_ALIASES.items():
        if key == q_lower:
            for alias in aliases:
                if alias not in queries:
                    queries.append(alias)
        elif key in words:
            for alias in aliases:
                replaced = q_lower.replace(key, alias, 1)
                if replaced not in queries:
                    queries.append(replaced)
    return queries[:5]
