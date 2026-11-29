import re


_TELUGU_AMOUNTS = {
    "రెండు వందల": 200,
    "నూట యాభై": 150,
    "ఏడు వందల యాభై": 750,
    "మూడు వందల": 300,
    "వెయ్యి": 1000,
    "రెండు వందల యాభై": 250,
    "ఐదు వందల": 500,
    "పన్నెండు వందల": 1200,
}

_AMBIGUITY_TOKENS = {
    "leka",
    "or",
    "లేదా",
    "కానీ",
    "sumaru",
    "సుమారు",
    "approx",
    "approximately",
    "around",
    "maybe",
    "emo",
    "ఏమో",
    "koncham",
    "కొంచెం",
}

_UNITS: dict[str, int] = {
    "oka": 1,
    "okati": 1,
    "ఒక": 1,
    "ఒకటి": 1,
    "rendu": 2,
    "రెండు": 2,
    "moodu": 3,
    "మూడు": 3,
    "nalugu": 4,
    "నాలుగు": 4,
    "aidu": 5,
    "ఐదు": 5,
    "aaru": 6,
    "ఆరు": 6,
    "edu": 7,
    "ఏడు": 7,
    "enimidi": 8,
    "ఎనిమిది": 8,
    "tommidi": 9,
    "తొమ్మిది": 9,
}

_TEENS: dict[str, int] = {
    "padi": 10,
    "పది": 10,
    "padakondu": 11,
    "పదకొండు": 11,
    "pannendu": 12,
    "పన్నెండు": 12,
    "padamoodu": 13,
    "పదమూడు": 13,
    "padanalugu": 14,
    "పద్నాలుగు": 14,
    "padihenu": 15,
    "పదిహేను": 15,
    "padaharu": 16,
    "పదహారు": 16,
    "padihedu": 17,
    "పదిహేడు": 17,
    "paddenimidi": 18,
    "పద్దెనిమిది": 18,
    "pandommidi": 19,
    "పందొమ్మిది": 19,
}

_TENS: dict[str, int] = {
    "iravai": 20,
    "iruvai": 20,
    "ఇరవై": 20,
    "muppai": 30,
    "ముప్పై": 30,
    "nalabhai": 40,
    "yabhai": 50,
    "యాభై": 50,
    "arabhai": 60,
    "అరవై": 60,
    "debbhai": 70,
    "డెబ్బై": 70,
    "enabhai": 80,
    "enabai": 80,
    "ఎనభై": 80,
    "tombhai": 90,
    "తొంభై": 90,
}

_HUNDRED_TOKENS = {"vanda", "vandalu", "vandala", "noota", "nooru", "వంద", "వందల", "నూరు", "నూట"}
_THOUSAND_TOKENS = {"veyyi", "veyi", "vela", "వెయ్యి"}
_ROMAN_THOUSAND_HUNDRED_MULTIPLIERS = {**_UNITS, **_TEENS}

_DIGIT_AMOUNT = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)")
_CURRENCY_SUFFIX = re.compile(
    r"\s+(?:రూపాయి|రూపాయలు|రూపాయల|rupayalu?|rupees?|rs\.?|inr)$",
    re.IGNORECASE,
)
_CURRENCY_BEFORE_PATTERN = re.compile(
    r"(?:₹\s*|rs\.?\s+|inr\s+)([a-zA-Z0-9,\u0C00-\u0C7F]+(?:\s+[a-zA-Z0-9,\u0C00-\u0C7F]+){0,3})",
    re.IGNORECASE,
)
_CURRENCY_AFTER_PATTERN = re.compile(
    r"([a-zA-Z0-9,\u0C00-\u0C7F]+(?:\s+[a-zA-Z0-9,\u0C00-\u0C7F]+){0,3})\s+"
    r"(?:రూపాయి|రూపాయలు|రూపాయల|rupayalu?|rupees?|rs\.?|inr)\b",
    re.IGNORECASE,
)


def _parse_under_hundred(tokens: list[str]) -> int | None:
    if len(tokens) == 1:
        tok = tokens[0]
        if tok in _UNITS:
            return _UNITS[tok]
        if tok in _TEENS:
            return _TEENS[tok]
        if tok in _TENS:
            return _TENS[tok]
        return None
    if len(tokens) == 2 and tokens[0] in _TENS and tokens[1] in _UNITS:
        return _TENS[tokens[0]] + _UNITS[tokens[1]]
    return None


def _parse_roman_or_composed_telugu(normalized: str) -> int | None:
    words = normalized.casefold().split()
    if not words or any(word in _AMBIGUITY_TOKENS for word in words):
        return None

    # Keep exact legacy behavior for explicit excluded script tokens like "నలభై" / "రెండు వేల".
    if normalized in {"నలభై", "రెండు వేల"}:
        return None

    under_hundred = _parse_under_hundred(words)
    if under_hundred is not None:
        return under_hundred

    if words == ["vanda"] or words == ["oka", "vanda"] or words == ["nooru"] or words == ["వంద"] or words == ["నూరు"]:
        return 100
    if words == ["veyyi"] or words == ["veyi"] or words == ["oka", "veyyi"]:
        return 1000

    # Handle "noota ..." (100 + remainder)
    if words[0] in {"noota", "vanda", "నూట", "వంద"} and len(words) >= 2:
        rem = _parse_under_hundred(words[1:])
        if rem is not None:
            return 100 + rem

    # Handle "<multiplier> vandala/vandalu [remainder]" or "<11..19> vandalu"
    for idx, tok in enumerate(words):
        if tok in {"vandala", "vandalu", "vanda", "వందల", "వందలు"} and idx == 1:
            mult = _ROMAN_THOUSAND_HUNDRED_MULTIPLIERS.get(words[0])
            if mult is not None:
                if len(words) == 2:
                    return mult * 100
                rem = _parse_under_hundred(words[2:])
                if rem is not None:
                    return mult * 100 + rem

    # Handle "veyyi [remainder]" (1000 + 1..999)
    if words[0] in _THOUSAND_TOKENS and len(words) >= 2:
        rem_str = " ".join(words[1:])
        rem = _parse_roman_or_composed_telugu(rem_str)
        if rem is not None and 0 < rem < 1000:
            return 1000 + rem

    # Handle "<unit> vela/veyyi [remainder]" strictly for Romanized "vela" (keeps "రెండు వేల" -> None).
    if len(words) >= 2 and words[1] in {"vela", "veyyi"} and words[0] in _UNITS:
        mult = _UNITS[words[0]]
        if len(words) == 2:
            return mult * 1000
        rem = _parse_roman_or_composed_telugu(" ".join(words[2:]))
        if rem is not None and 0 < rem < 1000:
            return mult * 1000 + rem

    return None


def parse_telugu_number(text: str) -> int | None:
    normalized = " ".join(text.split())
    if not normalized:
        return None

    if normalized.startswith("₹"):
        normalized = normalized[1:].strip()

    normalized = _CURRENCY_SUFFIX.sub("", normalized).strip()
    if not normalized:
        return None

    lowered_tokens = {tok.strip(",.?!").casefold() for tok in normalized.split()}
    if lowered_tokens & _AMBIGUITY_TOKENS:
        return None

    amount = _TELUGU_AMOUNTS.get(normalized)
    if amount is not None:
        return amount

    composed = _parse_roman_or_composed_telugu(normalized)
    if composed is not None:
        return composed

    if _DIGIT_AMOUNT.fullmatch(normalized) is None:
        return None

    amount = int(normalized.replace(",", ""))
    return amount if amount > 0 else None


def extract_telugu_amount_from_command(text: str) -> int | None:
    """Safely extract an explicit monetary amount from a mixed-language command.

    Returns None whenever uncertainty/ambiguity markers or conflicting amounts exist.
    """
    cleaned = " ".join(text.split())
    if not cleaned:
        return None

    lowered_words = {tok.strip(",.?!").casefold() for tok in cleaned.split()}
    if lowered_words & _AMBIGUITY_TOKENS:
        return None

    found_amounts: list[int] = []
    for match in _CURRENCY_AFTER_PATTERN.finditer(cleaned):
        tokens = match.group(1).strip().split()
        # Try longest suffix window first (e.g., ignore leading name/postposition "ki" in "ki vanda")
        for start in range(len(tokens)):
            candidate = " ".join(tokens[start:])
            parsed = parse_telugu_number(candidate)
            if parsed is not None:
                found_amounts.append(parsed)
                break

    for match in _CURRENCY_BEFORE_PATTERN.finditer(cleaned):
        tokens = match.group(1).strip().split()
        for end in range(len(tokens), 0, -1):
            candidate = " ".join(tokens[:end])
            parsed = parse_telugu_number(candidate)
            if parsed is not None:
                found_amounts.append(parsed)
                break

    unique_amounts = set(found_amounts)
    if len(unique_amounts) != 1:
        return None
    return next(iter(unique_amounts))
