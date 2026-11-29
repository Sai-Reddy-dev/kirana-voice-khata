import sqlite3
import unicodedata
from contextlib import closing

from rapidfuzz import fuzz, process


_HONORIFICS = {"anna", "akka", "garu", "bhai", "ji", "sir"}


def normalize_storage_name(name: str) -> str:
    """Normalize customer names consistently for storage and uniqueness checks."""
    normalized = unicodedata.normalize("NFKC", name)
    return " ".join(normalized.lower().split())


def normalize_customer_name(name: str) -> str:
    words = normalize_storage_name(name).split()
    while words and words[-1] in _HONORIFICS:
        words.pop()
    return " ".join(words)


def find_similar_customers(
    connection: sqlite3.Connection,
    name: str,
    exclude_customer_id: int | None = None,
    threshold: int = 85,
) -> list[dict]:
    """Return existing customers matching by honorific stripping or high fuzzy similarity."""
    target_storage = normalize_storage_name(name)
    target_base = normalize_customer_name(name)
    if not target_base:
        return []

    rows = connection.execute(
        "SELECT id, name, normalized_name, phone, is_active FROM customers ORDER BY id ASC"
    ).fetchall()
    similar: list[dict] = []
    for customer_id, existing_name, normalized_name, phone, is_active in rows:
        if exclude_customer_id is not None and int(customer_id) == exclude_customer_id:
            continue
        if normalize_storage_name(normalized_name) == target_storage:
            continue
        existing_base = normalize_customer_name(existing_name)
        if not existing_base:
            continue
        if existing_base == target_base:
            similar.append(
                {
                    "customer_id": int(customer_id),
                    "customer_name": existing_name,
                    "normalized_name": normalized_name,
                    "phone": phone,
                    "is_active": bool(is_active),
                    "score": 100.0,
                    "match_reason": "honorific_variant",
                }
            )
            continue
        score = float(fuzz.ratio(target_base, existing_base))
        if score >= threshold:
            similar.append(
                {
                    "customer_id": int(customer_id),
                    "customer_name": existing_name,
                    "normalized_name": normalized_name,
                    "phone": phone,
                    "is_active": bool(is_active),
                    "score": round(score, 1),
                    "match_reason": "similar_name",
                }
            )
    similar.sort(key=lambda item: (-item["score"], item["customer_id"]))
    return similar


def find_honorific_similar_customers(
    connection: sqlite3.Connection,
    name: str,
    exclude_customer_id: int | None = None,
) -> list[dict]:
    """Backward-compatible wrapper returning honorific and close name matches."""
    return find_similar_customers(
        connection, name, exclude_customer_id=exclude_customer_id
    )


def resolve_customer_on_connection(
    connection: sqlite3.Connection,
    name: str,
    threshold: int = 75,
    include_archived: bool = False,
) -> dict:
    if (
        not isinstance(threshold, int)
        or isinstance(threshold, bool)
        or not 0 <= threshold <= 100
    ):
        raise ValueError("threshold must be an integer between 0 and 100")

    normalized_name = normalize_customer_name(name)
    if not normalized_name:
        return {"status": "not_found", "matches": []}

    query = "SELECT id, name, normalized_name FROM customers"
    if not include_archived:
        query += " WHERE is_active = 1"
    customers = connection.execute(query).fetchall()

    if not customers:
        return {"status": "not_found", "matches": []}

    choices = [normalize_customer_name(customer[2]) for customer in customers]
    fuzzy_matches = process.extract(
        normalized_name,
        choices,
        scorer=fuzz.ratio,
        limit=None,
    )
    all_matches = [
        {
            "customer_id": int(customers[index][0]),
            "customer_name": customers[index][1],
            "score": score,
        }
        for _, score, index in fuzzy_matches
    ]
    all_matches.sort(key=lambda match: (-match["score"], match["customer_id"]))
    matches = [match for match in all_matches if match["score"] >= threshold]
    close_top_candidates = (
        len(all_matches) >= 2
        and all_matches[0]["score"] >= 60
        and all_matches[1]["score"] >= 60
        and all_matches[0]["score"] - all_matches[1]["score"] <= 10
    )

    if close_top_candidates:
        highest_score = all_matches[0]["score"]
        matches = [
            match
            for match in all_matches
            if match["score"] >= 60 and highest_score - match["score"] <= 10
        ]
        status = "multiple_matches"
    elif not matches:
        status = "not_found"
    elif len(matches) > 1:
        status = "multiple_matches"
    else:
        status = "matched"

    return {"status": status, "matches": matches}


def resolve_customer(
    name: str, threshold: int = 75, include_archived: bool = False
) -> dict:
    from .database import get_connection

    with closing(get_connection()) as connection:
        return resolve_customer_on_connection(
            connection,
            name,
            threshold,
            include_archived=include_archived,
        )
