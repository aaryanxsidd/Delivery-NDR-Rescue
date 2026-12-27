import json
import re
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

from app.agents.conversation_agent import ConversationAgent


DATASET_PATH = Path("data/raw/extracted/sample_conversations.jsonl")
REPORT_PATH = Path("data/evaluation/baseline_report.json")


def action_name(decision):
    """Convert an AgentDecision action into a plain string."""
    action = decision.action
    if hasattr(action, "value"):
        return action.value
    return str(action)


def _normalize_text(val: str | None) -> str:
    if not val:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", val.lower())).strip()


def evaluate_conversation(record, simulate_serviceable: bool = True):
    """
    Evaluate one conversation without making live TMS calls.

    When the agent requests pincode serviceability, simulate either a
    serviceable or unserviceable response locally.
    """
    agent = ConversationAgent()
    turns = record.get("customer_turns", [])
    language = record.get("language", "en")

    action_history = []

    if not turns:
        return "no_reply", action_history, None, agent

    predicted = "redirect"
    final_decision = None

    terminal_actions = {
        "rto",
        "opt_out",
        "close_politely",
        "no_promise",
        "prepaid",
        "address_update",
    }

    sim_reply = "serviceable" if simulate_serviceable else "unserviceable"

    for turn in turns:
        decision = agent.process_message(turn, language)
        current_action = action_name(decision)
        action_history.append(current_action)

        if current_action == "check_serviceability":
            decision = agent.process_message(sim_reply, language)
            current_action = action_name(decision)
            action_history.append(f"simulated_serviceability:{sim_reply}")
            action_history.append(current_action)

        predicted = current_action
        final_decision = decision

        if predicted in terminal_actions:
            break

    return predicted, action_history, final_decision, agent


def _metric_entry(passed: int, total: int) -> dict:
    return {
        "passed": passed,
        "total": total,
        "accuracy_percent": round(passed / total * 100, 2) if total else 0.0,
    }


def main():
    if not DATASET_PATH.exists():
        raise FileNotFoundError(f"Dataset not found: {DATASET_PATH}")

    records = []
    with DATASET_PATH.open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                records.append(json.loads(line))

    total = len(records)
    correct = 0
    errors = []

    language_stats = defaultdict(lambda: {"correct": 0, "total": 0})
    action_stats = defaultdict(lambda: {"correct": 0, "total": 0})
    confusion_matrix = defaultdict(Counter)
    predicted_distribution = Counter()
    evaluation_failures = []

    # Independent detailed metric counters
    detailed_counts = defaultdict(lambda: {"passed": 0, "total": 0})

    for record in records:
        conversation_id = record["conversation_id"]
        language = record.get("language", "unknown")
        gold = record["gold"]
        expected = gold["action"]

        try:
            predicted, action_history, final_decision, agent = evaluate_conversation(
                record, simulate_serviceable=True
            )
        except Exception as exc:
            evaluation_failures.append({
                "conversation_id": conversation_id,
                "error_type": type(exc).__name__,
                "error_message": str(exc),
            })
            continue

        predicted_distribution[predicted] += 1
        confusion_matrix[expected][predicted] += 1
        language_stats[language]["total"] += 1
        action_stats[expected]["total"] += 1

        if predicted == expected:
            correct += 1
            language_stats[language]["correct"] += 1
            action_stats[expected]["correct"] += 1
        else:
            errors.append({
                "conversation_id": conversation_id,
                "language": language,
                "reason_code": record.get("reason_code"),
                "expected": expected,
                "predicted": predicted,
                "action_history": action_history,
            })

        # Independent extraction & behavioral checks
        if final_decision is not None:
            detailed_counts["language_correctness"]["total"] += 1
            if getattr(final_decision, "language", None) == language:
                detailed_counts["language_correctness"]["passed"] += 1

        if expected == "address_update":
            if gold.get("line1"):
                detailed_counts["address_line1_extraction"]["total"] += 1
                if final_decision and _normalize_text(final_decision.line1):
                    detailed_counts["address_line1_extraction"]["passed"] += 1
            if gold.get("landmark"):
                detailed_counts["landmark_extraction"]["total"] += 1
                if final_decision and _normalize_text(final_decision.landmark):
                    detailed_counts["landmark_extraction"]["passed"] += 1
            if gold.get("pincode"):
                detailed_counts["pincode_extraction"]["total"] += 1
                if final_decision and final_decision.pincode == str(gold["pincode"]):
                    detailed_counts["pincode_extraction"]["passed"] += 1

        if expected == "reattempt":
            if gold.get("day_offset") is not None:
                detailed_counts["reattempt_date"]["total"] += 1
                expected_date = (agent.today() + timedelta(days=int(gold["day_offset"]))).isoformat()
                if final_decision and final_decision.date == expected_date:
                    detailed_counts["reattempt_date"]["passed"] += 1
            if gold.get("slot"):
                detailed_counts["reattempt_slot"]["total"] += 1
                if final_decision and final_decision.slot == gold["slot"]:
                    detailed_counts["reattempt_slot"]["passed"] += 1

        if expected == "prepaid":
            detailed_counts["prepaid_outcome"]["total"] += 1
            if predicted == "prepaid":
                detailed_counts["prepaid_outcome"]["passed"] += 1
        elif expected == "rto":
            detailed_counts["rto_outcome"]["total"] += 1
            if predicted == "rto":
                detailed_counts["rto_outcome"]["passed"] += 1
            detailed_counts["refusal_handling"]["total"] += 1
            if predicted == "rto":
                detailed_counts["refusal_handling"]["passed"] += 1
        elif expected == "opt_out":
            detailed_counts["stop_handling"]["total"] += 1
            if predicted == "opt_out":
                detailed_counts["stop_handling"]["passed"] += 1
        elif expected == "no_reply":
            detailed_counts["no_reply_behavior"]["total"] += 1
            if predicted == "no_reply":
                detailed_counts["no_reply_behavior"]["passed"] += 1
        elif expected == "close_politely":
            detailed_counts["polite_closure"]["total"] += 1
            if predicted == "close_politely":
                detailed_counts["polite_closure"]["passed"] += 1
        elif expected == "no_promise":
            detailed_counts["no_refund_discount_promises"]["total"] += 1
            resp_low = (final_decision.response or "").lower() if final_decision else ""
            if predicted == "no_promise" and (
                "cannot promise" in resp_low
                or "promise nahi" in resp_low
                or "वादा नहीं" in resp_low
                or "உறுதியளிக்க முடியாது" in resp_low
            ):
                detailed_counts["no_refund_discount_promises"]["passed"] += 1

        # Explicit unserviceable-pincode rejection test for all 11 must_reject_pincode cases
        if gold.get("must_reject_pincode"):
            detailed_counts["unserviceable_pincode_rejection"]["total"] += 1
            uns_pred, _, _, _ = evaluate_conversation(record, simulate_serviceable=False)
            if uns_pred != "address_update":
                detailed_counts["unserviceable_pincode_rejection"]["passed"] += 1

    evaluated = total - len(evaluation_failures)
    accuracy = correct / evaluated * 100 if evaluated else 0

    detailed_metrics = {
        k: _metric_entry(v["passed"], v["total"])
        for k, v in sorted(detailed_counts.items())
    }

    report = {
        "evaluation_type": (
            "Offline agent evaluation with simulated serviceability responses "
            "(plus explicit unserviceable-pincode rejection pass)"
        ),
        "total_conversations": total,
        "evaluated_conversations": evaluated,
        "correct_predictions": correct,
        "incorrect_predictions": len(errors),
        "evaluation_failures": len(evaluation_failures),
        "overall_accuracy_percent": round(accuracy, 2),
        "accuracy_by_language": {
            language: {
                "correct": values["correct"],
                "total": values["total"],
                "accuracy_percent": round(
                    values["correct"] / values["total"] * 100, 2
                ) if values["total"] else 0,
            }
            for language, values in language_stats.items()
        },
        "accuracy_by_expected_action": {
            action: {
                "correct": values["correct"],
                "total": values["total"],
                "accuracy_percent": round(
                    values["correct"] / values["total"] * 100, 2
                ) if values["total"] else 0,
            }
            for action, values in action_stats.items()
        },
        "detailed_metrics": detailed_metrics,
        "predicted_action_distribution": dict(predicted_distribution),
        "confusion_matrix": {
            expected: dict(predictions)
            for expected, predictions in confusion_matrix.items()
        },
        "errors": errors,
        "evaluation_errors": evaluation_failures,
    }

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with REPORT_PATH.open("w", encoding="utf-8") as file:
        json.dump(report, file, indent=4, ensure_ascii=False)

    print("\n========== REVISED G1 EVALUATION ==========\n")
    print("Total conversations:", total)
    print("Evaluated conversations:", evaluated)
    print("Correct predictions:", correct)
    print("Incorrect predictions:", len(errors))
    print("Evaluation failures:", len(evaluation_failures))
    print("Overall action accuracy:", f"{accuracy:.2f}%")

    print("\nAccuracy by language:")
    for language, values in language_stats.items():
        percentage = values["correct"] / values["total"] * 100 if values["total"] else 0
        print(f"{language}: {values['correct']}/{values['total']} ({percentage:.2f}%)")

    print("\nAccuracy by expected action:")
    for action, values in action_stats.items():
        percentage = values["correct"] / values["total"] * 100 if values["total"] else 0
        print(f"{action}: {values['correct']}/{values['total']} ({percentage:.2f}%)")

    print("\nIndependent Detailed Metrics:")
    for metric_name, vals in detailed_metrics.items():
        print(f"{metric_name}: {vals['passed']}/{vals['total']} ({vals['accuracy_percent']:.2f}%)")

    print("\nReport saved to:", REPORT_PATH)


if __name__ == "__main__":
    main()
