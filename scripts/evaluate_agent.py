import sys
from pathlib import Path

# Add the project root to Python's import path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


import json
from collections import defaultdict

from app.agents.conversation_agent import ConversationAgent
from app.models.agent_decision import ActionType


DATASET_PATH = (
    PROJECT_ROOT
    / "data"
    / "raw"
    / "extracted"
    / "sample_conversations.jsonl"
)


def evaluate_agent():

    agent = ConversationAgent()

    total = 0
    correct = 0

    results_by_action = defaultdict(
        lambda: {"total": 0, "correct": 0}
    )

    with open(DATASET_PATH, "r", encoding="utf-8") as file:

        for line in file:

            conversation = json.loads(line)

            # Expected outcome from the dataset
            expected = conversation["gold"]["action"]

            # Customer messages
            customer_turns = conversation["customer_turns"]

            # Handle conversations where the customer never replies
            if not customer_turns:
                predicted = ActionType.NO_REPLY.value

            else:
                # Process each customer message in order
                decisions = []

                for message in customer_turns:
                    result = agent.process_message(
                        message,
                        conversation["language"]
                    )

                    decisions.append(result.action.value)

                # Use the last recognised intent.
                # If none was recognised, use redirect.
                recognised = [
                    action for action in decisions
                    if action != ActionType.REDIRECT.value
                ]

                predicted = (
                    recognised[-1]
                    if recognised
                    else ActionType.REDIRECT.value
                )

            total += 1

            action_stats = results_by_action[expected]
            action_stats["total"] += 1

            if predicted == expected:
                correct += 1
                action_stats["correct"] += 1

    accuracy = (correct / total) * 100 if total else 0

    print("\n========== AGENT EVALUATION ==========")
    print(f"Total conversations : {total}")
    print(f"Correct predictions : {correct}")
    print(f"Incorrect predictions: {total - correct}")
    print(f"Accuracy            : {accuracy:.2f}%")

    print("\n========== RESULTS BY ACTION ==========")

    for action, stats in sorted(results_by_action.items()):

        action_accuracy = (
            stats["correct"] / stats["total"] * 100
        )

        print(
            f"{action:18} "
            f"{stats['correct']}/{stats['total']} "
            f"({action_accuracy:.2f}%)"
        )


if __name__ == "__main__":
    evaluate_agent()
