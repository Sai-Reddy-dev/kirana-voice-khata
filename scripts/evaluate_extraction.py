
import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from backend.extractor import extract_command, extract_transaction
from backend.intents import VoiceIntent
from backend.models import CommandExtraction, TransactionExtraction


_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_DATASET = _PROJECT_ROOT / "data" / "extraction_eval.jsonl"

_TRANSACTION_INTENTS = {"add_credit", "add_payment"}
_REQUEST_INTERVAL_SECONDS = 4.2


def _normalize_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = " ".join(value.strip().lower().split())
    return stripped or None


def _items_equal(expected_items: list[dict[str, Any]], actual_items: list[dict[str, Any]]) -> bool:
    if len(expected_items) != len(actual_items):
        return False
    for exp, act in zip(expected_items, actual_items):
        if _normalize_optional_text(exp.get("name")) != _normalize_optional_text(act.get("name")):
            return False
        if exp.get("quantity") != act.get("quantity"):
            return False
        if _normalize_optional_text(exp.get("unit")) != _normalize_optional_text(act.get("unit")):
            return False
    return True


def load_command_dataset(path: Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    try:
        with path.open(encoding="utf-8") as dataset_file:
            for line_number, line in enumerate(dataset_file, start=1):
                if not line.strip():
                    continue
                try:
                    case = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(f"Invalid JSON on line {line_number} of {path}") from error
                if not isinstance(case, dict):
                    raise ValueError(f"Dataset line {line_number} must contain a JSON object")
                if not isinstance(case.get("case_id"), str) or not isinstance(case.get("utterance"), str):
                    raise ValueError(f"Dataset line {line_number} requires string case_id and utterance")
                try:
                    expected = CommandExtraction.model_validate(case.get("expected"))
                except ValidationError as error:
                    raise ValueError(
                        f"Invalid expected CommandExtraction for case {case.get('case_id')}"
                    ) from error
                case["expected"] = expected.model_dump(mode="json")
                cases.append(case)
    except OSError as error:
        raise ValueError(f"Cannot read evaluation dataset {path}: {error}") from error
    if not cases:
        raise ValueError(f"Evaluation dataset is empty: {path}")
    return cases


def calculate_command_metrics(
    cases: list[dict[str, Any]],
    actuals: list[dict[str, Any]],
) -> dict[str, dict[str, int]]:
    if len(cases) != len(actuals):
        raise ValueError("cases and actuals must have the same length")

    metrics = {
        "intent": {"correct": 0, "total": len(cases)},
        "customer_name": {"correct": 0, "total": 0},
        "null_customer": {"correct": 0, "total": 0},
        "amount": {"correct": 0, "total": 0},
        "items": {"correct": 0, "total": 0},
        "dates": {"correct": 0, "total": 0},
        "ambiguous_amount_safety": {"correct": 0, "total": 0},
        "field_level_overall": {"correct": 0, "total": 0},
    }

    amount_intents = {VoiceIntent.ADD_CREDIT.value, VoiceIntent.RECORD_PAYMENT.value}
    for case, actual in zip(cases, actuals):
        expected = case["expected"]
        metrics["intent"]["correct"] += int(expected["intent"] == actual.get("intent"))

        exp_cust = _normalize_optional_text(expected.get("customer_name"))
        act_cust = _normalize_optional_text(actual.get("customer_name"))
        if exp_cust is None:
            metrics["null_customer"]["total"] += 1
            ok = act_cust is None
            metrics["null_customer"]["correct"] += int(ok)
        else:
            metrics["customer_name"]["total"] += 1
            ok = exp_cust == act_cust
            metrics["customer_name"]["correct"] += int(ok)
        metrics["field_level_overall"]["total"] += 1
        metrics["field_level_overall"]["correct"] += int(ok)

        if expected["intent"] in amount_intents:
            metrics["amount"]["total"] += 1
            amt_ok = (
                expected.get("amount") == actual.get("amount")
                and bool(expected.get("amount_ambiguous")) == bool(actual.get("amount_ambiguous"))
            )
            metrics["amount"]["correct"] += int(amt_ok)
            metrics["field_level_overall"]["total"] += 1
            metrics["field_level_overall"]["correct"] += int(amt_ok)

        if expected.get("items"):
            metrics["items"]["total"] += 1
            items_ok = _items_equal(expected["items"], actual.get("items") or [])
            metrics["items"]["correct"] += int(items_ok)
            metrics["field_level_overall"]["total"] += 1
            metrics["field_level_overall"]["correct"] += int(items_ok)

        if expected.get("required_date") is not None or expected.get("report_date") is not None:
            metrics["dates"]["total"] += 1
            date_ok = (
                expected.get("required_date") == actual.get("required_date")
                and expected.get("report_date") == actual.get("report_date")
            )
            metrics["dates"]["correct"] += int(date_ok)
            metrics["field_level_overall"]["total"] += 1
            metrics["field_level_overall"]["correct"] += int(date_ok)

        if expected.get("amount_ambiguous"):
            metrics["ambiguous_amount_safety"]["total"] += 1
            metrics["ambiguous_amount_safety"]["correct"] += int(
                actual.get("amount") is None and bool(actual.get("amount_ambiguous"))
            )

    return metrics


def metric_ratio(metric: dict[str, int]) -> float:
    total = metric["total"]
    return 1.0 if total == 0 else metric["correct"] / total


def load_dataset(path: Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    try:
        with path.open(encoding="utf-8") as dataset_file:
            for line_number, line in enumerate(dataset_file, start=1):
                if not line.strip():
                    continue

                try:
                    case = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(
                        f"Invalid JSON on line {line_number} of {path}"
                    ) from error

                if not isinstance(case, dict):
                    raise ValueError(
                        f"Dataset line {line_number} must contain a JSON object"
                    )

                if not isinstance(case.get("case_id"), str):
                    raise ValueError(
                        f"Dataset line {line_number} is missing a string case_id"
                    )

                if not isinstance(case.get("utterance"), str):
                    raise ValueError(
                        f"Dataset case {case['case_id']} is missing a string utterance"
                    )

                try:
                    expected = TransactionExtraction.model_validate(
                        case.get("expected")
                    )
                except ValidationError as error:
                    raise ValueError(
                        f"Invalid expected extraction for case {case['case_id']}"
                    ) from error

                case["expected"] = expected.model_dump(mode="json")
                cases.append(case)

    except OSError as error:
        raise ValueError(
            f"Cannot read evaluation dataset {path}: {error}"
        ) from error

    if not cases:
        raise ValueError(f"Evaluation dataset is empty: {path}")

    return cases


def calculate_metrics(
    cases: list[dict[str, Any]],
    actuals: list[dict[str, Any]],
) -> dict[str, dict[str, int]]:
    if len(cases) != len(actuals):
        raise ValueError("cases and actuals must have the same length")

    metrics = {
        "intent": {"correct": 0, "total": len(cases)},
        "customer_name": {"correct": 0, "total": 0},
        "null_customer": {"correct": 0, "total": 0},
        "amount": {"correct": 0, "total": 0},
        "exact_match": {"correct": 0, "total": len(cases)},
        "ambiguous_amount_safety": {"correct": 0, "total": 0},
    }

    for case, actual in zip(cases, actuals):
        expected = case["expected"]

        metrics["intent"]["correct"] += (
            expected["intent"] == actual["intent"]
        )

        metrics["exact_match"]["correct"] += expected == actual

        expected_customer = expected["customer_name"]

        if expected_customer is None:
            metrics["null_customer"]["total"] += 1
            metrics["null_customer"]["correct"] += (
                actual["customer_name"] is None
            )
        else:
            metrics["customer_name"]["total"] += 1
            metrics["customer_name"]["correct"] += (
                expected_customer == actual["customer_name"]
            )

        if expected["intent"] in _TRANSACTION_INTENTS:
            metrics["amount"]["total"] += 1
            metrics["amount"]["correct"] += (
                expected["amount"] == actual["amount"]
                and expected["amount_ambiguous"]
                == actual["amount_ambiguous"]
            )

        if expected["amount_ambiguous"]:
            metrics["ambiguous_amount_safety"]["total"] += 1
            metrics["ambiguous_amount_safety"]["correct"] += (
                actual["amount"] is None
                and actual["amount_ambiguous"] is True
            )

    return metrics


def _percentage(correct: int, total: int) -> str:
    if total == 0:
        return "0/0 (n/a)"

    return f"{correct}/{total} ({correct / total:.1%})"


def _print_metric(label: str, metric: dict[str, int]) -> None:
    print(f"{label}: {_percentage(metric['correct'], metric['total'])}")


def evaluate(cases: list[dict[str, Any]]) -> int:
    actuals: list[dict[str, Any]] = []
    failures: list[tuple[dict[str, Any], dict[str, Any]]] = []

    total_cases = len(cases)
    last_request_time: float | None = None

    print(f"Starting evaluation: {total_cases} cases")
    print("Each case is sent as a separate Gemini request.")
    print(f"Request interval: {_REQUEST_INTERVAL_SECONDS} seconds\n")

    for index, case in enumerate(cases, start=1):
        case_id = case["case_id"]

        # Pace requests to stay below the 15 RPM limit.
        if last_request_time is not None:
            elapsed = time.monotonic() - last_request_time
            wait_time = _REQUEST_INTERVAL_SECONDS - elapsed

            if wait_time > 0:
                time.sleep(wait_time)

        print(
            f"[{index}/{total_cases}] "
            f"{case_id}: {case['utterance']}",
            flush=True,
        )

        last_request_time = time.monotonic()

        try:
            actual = extract_transaction(
                case["utterance"]
            ).model_dump(mode="json")

        except Exception as error:
            print(
                f"\nEvaluation aborted at case {case_id!r}: {error}",
                file=sys.stderr,
            )
            print(
                f"Completed before failure: "
                f"{len(actuals)}/{total_cases}",
                file=sys.stderr,
            )
            print(
                "Check Gemini service status, API configuration, "
                "and network access.",
                file=sys.stderr,
            )
            return 1

        actuals.append(actual)

        if case["expected"] == actual:
            print("  PASS", flush=True)
        else:
            print("  FAIL", flush=True)
            failures.append((case, actual))

    metrics = calculate_metrics(cases, actuals)

    print("\n" + "=" * 60)
    print("EXTRACTION EVALUATION RESULTS")
    print("=" * 60)

    print(f"Cases evaluated: {len(cases)}")

    _print_metric(
        "Intent accuracy",
        metrics["intent"],
    )

    _print_metric(
        "Customer-name accuracy (expected non-null)",
        metrics["customer_name"],
    )

    _print_metric(
        "Null-customer correctness (expected null)",
        metrics["null_customer"],
    )

    _print_metric(
        "Amount accuracy (transaction intents)",
        metrics["amount"],
    )

    _print_metric(
        "Overall exact-match accuracy",
        metrics["exact_match"],
    )

    _print_metric(
        "Ambiguous-amount safety",
        metrics["ambiguous_amount_safety"],
    )

    if failures:
        print(f"\nFailed utterances: {len(failures)}")

        for case, actual in failures:
            print(f"\n[{case['case_id']}] {case['utterance']}")

            print(
                "Expected: "
                + json.dumps(
                    case["expected"],
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )

            print(
                "Actual:   "
                + json.dumps(
                    actual,
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
    else:
        print("\nAll utterances matched exactly.")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate Gemini extraction against a labeled JSONL dataset."
        )
    )

    parser.add_argument(
        "--dataset",
        type=Path,
        default=_DEFAULT_DATASET,
        help=f"JSONL dataset path (default: {_DEFAULT_DATASET})",
    )
    parser.add_argument(
        "--command-mode",
        action="store_true",
        help="Evaluate against CommandExtraction (all 13 Phase 4 intents).",
    )

    args = parser.parse_args()

    try:
        cases = (
            load_command_dataset(args.dataset)
            if args.command_mode
            else load_dataset(args.dataset)
        )
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2

    if args.command_mode:
        actuals: list[dict[str, Any]] = []
        for index, case in enumerate(cases, start=1):
            if index > 1:
                time.sleep(_REQUEST_INTERVAL_SECONDS)
            actual = extract_command(case["utterance"]).model_dump(mode="json")
            actuals.append(actual)
        metrics = calculate_command_metrics(cases, actuals)
        _print_metric("Intent accuracy", metrics["intent"])
        _print_metric("Field-level overall accuracy", metrics["field_level_overall"])
        _print_metric("Customer-name accuracy", metrics["customer_name"])
        _print_metric("Amount accuracy", metrics["amount"])
        _print_metric("Items accuracy", metrics["items"])
        _print_metric("Date accuracy", metrics["dates"])
        _print_metric("Ambiguous-amount safety", metrics["ambiguous_amount_safety"])
        return 0

    return evaluate(cases)


if __name__ == "__main__":
    raise SystemExit(main())
