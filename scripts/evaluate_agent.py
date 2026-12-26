import json
from collections import Counter, defaultdict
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


def evaluate_conversation(record):
    """
    Evaluate one conversation without making live TMS calls.

    When the agent requests pincode serviceability, simulate a
    successful serviceability response locally.
    """

    agent = ConversationAgent()

    turns = record.get("customer_turns", [])
    language = record.get("language", "en")

    action_history = []

    if not turns:
        return "no_reply", action_history, None

    predicted = "redirect"

    # Outcomes that should not be overwritten by later messages.
    terminal_actions = {
        "rto",
        "opt_out",
        "close_politely",
        "no_promise",
        "prepaid",
        "address_update",
    }

    for turn in turns:
        decision = agent.process_message(turn, language)
        current_action = action_name(decision)

        action_history.append(current_action)

        # Simulate the backend's serviceability response.
        # This does NOT make a real TMS request.
        if current_action == "check_serviceability":
            decision = agent.process_message(
                "serviceable",
                language
            )

            current_action = action_name(decision)

            action_history.append(
                "simulated_serviceability:serviceable"
            )

            action_history.append(current_action)

        predicted = current_action

        # Do not let later messages overwrite a terminal outcome.
        if predicted in terminal_actions:
            break

    return predicted, action_history, None


def main():
    if not DATASET_PATH.exists():
        raise FileNotFoundError(
            f"Dataset not found: {DATASET_PATH}"
        )

    records = []

    with DATASET_PATH.open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                records.append(json.loads(line))

    total = len(records)

    correct = 0
    errors = []

    language_stats = defaultdict(
        lambda: {"correct": 0, "total": 0}
    )

    action_stats = defaultdict(
        lambda: {"correct": 0, "total": 0}
    )

    confusion_matrix = defaultdict(Counter)
    predicted_distribution = Counter()
    evaluation_failures = []

    for record in records:
        conversation_id = record["conversation_id"]
        language = record.get("language", "unknown")
        expected = record["gold"]["action"]

        try:
            predicted, action_history, _ = evaluate_conversation(
                record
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

        is_correct = predicted == expected

        if is_correct:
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

    evaluated = total - len(evaluation_failures)

    accuracy = (
        correct / evaluated * 100
        if evaluated else 0
    )

    report = {
        "evaluation_type": (
            "Offline agent evaluation with simulated "
            "successful serviceability responses"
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
                    values["correct"] / values["total"] * 100,
                    2
                ) if values["total"] else 0,
            }
            for language, values in language_stats.items()
        },

        "accuracy_by_expected_action": {
            action: {
                "correct": values["correct"],
                "total": values["total"],
                "accuracy_percent": round(
                    values["correct"] / values["total"] * 100,
                    2
                ) if values["total"] else 0,
            }
            for action, values in action_stats.items()
        },

        "predicted_action_distribution": dict(
            predicted_distribution
        ),

        "confusion_matrix": {
            expected: dict(predictions)
            for expected, predictions in confusion_matrix.items()
        },

        "errors": errors,
        "evaluation_errors": evaluation_failures,
    }

    REPORT_PATH.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with REPORT_PATH.open("w", encoding="utf-8") as file:
        json.dump(
            report,
            file,
            indent=4,
            ensure_ascii=False
        )

    print("\n========== REVISED G1 EVALUATION ==========\n")

    print("Total conversations:", total)
    print("Evaluated conversations:", evaluated)
    print("Correct predictions:", correct)
    print("Incorrect predictions:", len(errors))
    print("Evaluation failures:", len(evaluation_failures))
    print("Overall accuracy:", f"{accuracy:.2f}%")

    print("\nAccuracy by language:")

    for language, values in language_stats.items():
        percentage = (
            values["correct"] / values["total"] * 100
            if values["total"] else 0
        )

        print(
            f"{language}: "
            f"{values['correct']}/{values['total']} "
            f"({percentage:.2f}%)"
        )

    print("\nAccuracy by expected action:")

    for action, values in action_stats.items():
        percentage = (
            values["correct"] / values["total"] * 100
            if values["total"] else 0
        )

        print(
            f"{action}: "
            f"{values['correct']}/{values['total']} "
            f"({percentage:.2f}%)"
        )

    print("\nPredicted action distribution:")

    for action, count in predicted_distribution.items():
        print(f"{action}: {count}")

    print("\nReport saved to:", REPORT_PATH)


if __name__ == "__main__":
    main()