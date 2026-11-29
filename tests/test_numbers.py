import pytest

from backend import database, ledger, pipeline
from backend.numbers import extract_telugu_amount_from_command, parse_telugu_number


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("రెండు వందల", 200),
        ("నూట యాభై", 150),
        ("ఏడు వందల యాభై", 750),
        ("మూడు వందల", 300),
        ("వెయ్యి", 1000),
        ("రెండు వందల యాభై", 250),
        ("ఐదు వందల", 500),
        ("పన్నెండు వందల", 1200),
        ("Vanda", 100),
        ("vanda rupayalu", 100),
        ("వంద రూపాయలు", 100),
        ("Iravai", 20),
        ("Muppai", 30),
        ("Enabhai", 80),
        ("noota iravai", 120),
        ("rendu vandala enabhai", 280),
        ("aidu vandala muppai rupees", 530),
        ("500 rupayalu", 500),
        ("500", 500),
        ("1200", 1200),
        ("1,200", 1200),
        ("12,345", 12345),
        ("₹1,200", 1200),
        ("250 రూపాయలు", 250),
        ("రెండు వందల రూపాయలు", 200),
        ("₹రెండు వందల", 200),
        ("  250  ", 250),
        ("  రెండు   వందల  ", 200),
        ("12,00", None),
        ("1,20,000", None),
        ("1,,200", None),
        ("నలభై", None),
        ("రెండు వేల", None),
        ("రెండు వందలలా లేదా ఐదు వందలలా", None),
        ("vanda leka rendu vandalu", None),
        ("sumaru iravai", None),
        ("200 లేదా 500", None),
        ("2 kilo biyyam", None),
        ("రమేష్ కి 250 రూపాయలు సరుకు రాసుకో", None),
        ("", None),
    ],
)
def test_parse_telugu_number(text: str, expected: int | None) -> None:
    assert parse_telugu_number(text) == expected


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("Ramesh ki vanda rupayalu appu rayi.", 100),
        ("Suresh iravai rupees ichadu.", 20),
        ("Lakshmi ki muppai rupayalu credit add chey.", 30),
        ("Sita daggara enabhai rupees collect chesanu.", 80),
        ("Ramesh ki aidu vandala muppai rupayalu appu", 530),
        ("Ramesh ki vanda leka rendu vandalu rupayalu appu", None),
        ("Suresh sumaru enabhai rupees ichadu", None),
        ("Geetha ki 2 kilo biyyam appu lo ivvu", None),
        ("Ramesh ki 200 leka 500 rupees appu", None),
    ],
)
def test_extract_telugu_amount_from_mixed_command(
    command: str, expected: int | None
) -> None:
    assert extract_telugu_amount_from_command(command) == expected


def test_pipeline_uses_telugu_number_parser_on_mixed_commands(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "telugu_nums.db")
    database.init_db()
    cid = ledger.add_customer("Ramesh")

    # Simulate extractor missing amount on mixed-language spoken Telugu number word.
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "add_credit",
            "customer_name": "Ramesh",
            "amount": None,
            "items": [],
            "confidence": "medium",
            "amount_ambiguous": False,
            "description": None,
        },
    )

    result = pipeline.handle_text("Ramesh ki enabhai rupayalu appu rayi.")
    assert result["status"] == "confirmation_required"
    assert result["customer"]["customer_id"] == cid
    assert result["transaction"]["amount"] == 80

    # Unclear amounts never get guessed.
    ambiguous = pipeline.handle_text("Ramesh ki vanda leka iravai rupayalu appu rayi.")
    assert ambiguous["status"] == "clarification_required"
    assert ambiguous["missing_field"] == "amount"
