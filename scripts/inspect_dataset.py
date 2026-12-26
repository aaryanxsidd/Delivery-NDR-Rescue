
import json
from pathlib import Path
from collections import Counter

DATA_DIR = Path("data/raw/extracted")


def load_jsonl(filename):
    records = []

    with open(DATA_DIR / filename, "r", encoding="utf-8") as file:
        for line in file:
            if line.strip():
                records.append(json.loads(line))

    return records


def inspect_nested_fields(records, field_name):
    print(f"\nNested structure: {field_name}")

    nested_keys = Counter()

    for record in records:
        value = record.get(field_name)

        if isinstance(value, dict):
            nested_keys.update(value.keys())

        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    nested_keys.update(item.keys())

    print("Fields found:")

    for key, count in nested_keys.items():
        print(f"  - {key}: found {count} times")


def inspect_categories(records, field_name):
    print(f"\nDistribution: {field_name}")

    counts = Counter(
        str(record.get(field_name))
        for record in records
    )

    for value, count in counts.most_common():
        print(f"  - {value}: {count}")


# Load datasets
ndr_records = load_jsonl("ndr_events.jsonl")
conversation_records = load_jsonl("sample_conversations.jsonl")

print("=" * 55)
print("DETAILED NDR DATASET INSPECTION")
print("=" * 55)

print(f"Total NDR records: {len(ndr_records)}")

# Inspect nested structures without printing personal values
for field in ["customer", "address", "items"]:
    inspect_nested_fields(ndr_records, field)

# Inspect important categorical distributions
for field in ["reason_code", "payment_mode", "brand"]:
    inspect_categories(ndr_records, field)

print("\n" + "=" * 55)
print("DETAILED CONVERSATION DATASET INSPECTION")
print("=" * 55)

print(f"Total conversations: {len(conversation_records)}")

for field in ["reason_code", "language", "brand", "city"]:
    inspect_categories(conversation_records, field)

# Inspect customer message structure
inspect_nested_fields(conversation_records, "customer_turns")

# Inspect expected outcome structure
inspect_nested_fields(conversation_records, "gold")

# Count conversations with no customer replies
empty_conversations = sum(
    1 for record in conversation_records
    if not record.get("customer_turns")
)

print(
    f"\nConversations without customer replies: "
    f"{empty_conversations}"
)

print("\nDetailed inspection completed!")

print("\n" + "=" * 55)
print("CONVERSATION OUTCOME ANALYSIS")
print("=" * 55)

# Count expected actions
actions = Counter(
    record["gold"].get("action", "MISSING")
    for record in conversation_records
)

print("\nExpected outcome actions:")

for action, count in actions.most_common():
    print(f"  - {action}: {count}")


# Inspect customer message data types
turn_types = Counter()
turn_lengths = []

for record in conversation_records:
    turns = record.get("customer_turns", [])
    turn_lengths.append(len(turns))

    for turn in turns:
        turn_types[type(turn).__name__] += 1

print("\nCustomer message data types:")
for turn_type, count in turn_types.items():
    print(f"  - {turn_type}: {count}")

print("\nConversation message statistics:")
print(f"  - Average messages: {sum(turn_lengths) / len(turn_lengths):.2f}")
print(f"  - Maximum messages: {max(turn_lengths)}")
print(f"  - Minimum messages: {min(turn_lengths)}")

print("\nGold outcome field frequency:")
gold_fields = Counter()

for record in conversation_records:
    gold_fields.update(record.get("gold", {}).keys())

for field, count in gold_fields.most_common():
    print(f"  - {field}: {count}")

print("\nOutcome analysis completed!")

