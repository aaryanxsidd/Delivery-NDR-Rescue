
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

DATASET_PATH = (
    PROJECT_ROOT
    / "data"
    / "raw"
    / "extracted"
    / "sample_conversations.jsonl"
)


def inspect_cases():

    target_actions = ["address_update"]

    examples = {action: [] for action in target_actions}

    with open(DATASET_PATH, "r", encoding="utf-8") as file:

        for line in file:
            conversation = json.loads(line)

            action = conversation["gold"]["action"]

            if (
                action in target_actions
                and conversation["gold"].get("must_reject_pincode") is not None
                and len(examples[action]) < 10
         ):
                examples[action].append(conversation)

    for action, cases in examples.items():

        print("\n" + "=" * 60)
        print(f"ACTION: {action}")
        print("=" * 60)

        for case in cases:
            print(f"\nConversation ID: {case['conversation_id']}")
            print(f"Language: {case['language']}")

            print("Customer messages:")
            for message in case["customer_turns"]:
                print(f"  - {message}")

            print("Expected outcome:")
            print(json.dumps(case["gold"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    inspect_cases()
