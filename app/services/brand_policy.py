import json
import re
from dataclasses import dataclass, field

from app.agents.conversation_agent import SUPPORTED_LANGUAGES

VALID_BRAND_ACTIONS = frozenset(
    {"reattempt", "address_update", "prepaid", "rto", "opt_out"}
)
VALID_TONES = frozenset({"polite", "concise", "warm", "formal"})


@dataclass(frozen=True)
class BrandPolicy:
    """Backend-enforced per-brand policy for NDR recovery."""

    brand_id: str
    display_name: str
    supported_languages: tuple[str, ...] = ("en", "hi", "hinglish", "ta")
    tone: str = "polite"
    allowed_actions: frozenset[str] = field(
        default_factory=lambda: VALID_BRAND_ACTIONS
    )
    disabled_actions: frozenset[str] = field(default_factory=frozenset)


def validate_brand_config(policy: BrandPolicy) -> BrandPolicy:
    """Validate a BrandPolicy and reject unsafe or contradictory settings."""
    if not policy.brand_id or not policy.brand_id.strip():
        raise ValueError("BrandPolicy.brand_id must be non-empty.")
    if not policy.display_name or not policy.display_name.strip():
        raise ValueError("BrandPolicy.display_name must be non-empty.")
    if not policy.supported_languages:
        raise ValueError("BrandPolicy.supported_languages must not be empty.")
    invalid_langs = set(policy.supported_languages) - SUPPORTED_LANGUAGES
    if invalid_langs:
        raise ValueError(
            f"Unsupported languages in brand {policy.brand_id!r}: {sorted(invalid_langs)}"
        )
    if policy.tone not in VALID_TONES:
        raise ValueError(
            f"Invalid tone {policy.tone!r} for brand {policy.brand_id!r}; expected one of {sorted(VALID_TONES)}"
        )
    invalid_allowed = set(policy.allowed_actions) - VALID_BRAND_ACTIONS
    invalid_disabled = set(policy.disabled_actions) - VALID_BRAND_ACTIONS
    if invalid_allowed or invalid_disabled:
        raise ValueError(
            f"Invalid actions in brand {policy.brand_id!r}: "
            f"allowed={sorted(invalid_allowed)}, disabled={sorted(invalid_disabled)}"
        )
    overlap = set(policy.allowed_actions) & set(policy.disabled_actions)
    if overlap:
        raise ValueError(
            f"Actions cannot be both allowed and disabled for {policy.brand_id!r}: {sorted(overlap)}"
        )
    if "opt_out" in policy.disabled_actions or "opt_out" not in policy.allowed_actions:
        raise ValueError(
            f"Action 'opt_out' must always remain allowed for {policy.brand_id!r}."
        )
    return policy


DEFAULT_BRAND_POLICY = validate_brand_config(
    BrandPolicy(
        brand_id="default",
        display_name="Dellivery Partner Brand",
        supported_languages=("en", "hi", "hinglish", "ta"),
        tone="polite",
        allowed_actions=VALID_BRAND_ACTIONS,
        disabled_actions=frozenset(),
    )
)

# Built-in brand policies (safe defaults; unknown brands fall back to DEFAULT_BRAND_POLICY)
_BUILTIN_POLICIES: dict[str, BrandPolicy] = {
    "default": DEFAULT_BRAND_POLICY,
    "wakefit": validate_brand_config(
        BrandPolicy(
            brand_id="wakefit",
            display_name="Wakefit",
            supported_languages=("en", "hi", "hinglish", "ta"),
            tone="warm",
            allowed_actions=VALID_BRAND_ACTIONS,
            disabled_actions=frozenset(),
        )
    ),
    "plum": validate_brand_config(
        BrandPolicy(
            brand_id="plum",
            display_name="Plum",
            supported_languages=("en", "hi", "hinglish", "ta"),
            tone="polite",
            allowed_actions=VALID_BRAND_ACTIONS,
            disabled_actions=frozenset(),
        )
    ),
    # Example policy-restricted brand for local testing & policy enforcement verification
    "no_prepaid_brand": validate_brand_config(
        BrandPolicy(
            brand_id="no_prepaid_brand",
            display_name="COD-Only Direct",
            supported_languages=("en", "hi", "hinglish"),
            tone="concise",
            allowed_actions=frozenset({"reattempt", "address_update", "rto", "opt_out"}),
            disabled_actions=frozenset({"prepaid"}),
        )
    ),
}


def _normalize_brand_key(brand_name: str | None) -> str:
    if not isinstance(brand_name, str) or not brand_name.strip():
        return "default"
    cleaned = re.sub(r"[^a-z0-9]+", "_", brand_name.strip().lower()).strip("_")
    return cleaned or "default"


def parse_brand_policy_dict(data: dict) -> BrandPolicy:
    """Construct and validate a BrandPolicy from a JSON/dict payload."""
    if not isinstance(data, dict):
        raise ValueError("Brand configuration must be a JSON object.")
    disabled = frozenset(data.get("disabled_actions") or ())
    if "allowed_actions" in data and data["allowed_actions"] is not None:
        allowed = frozenset(data["allowed_actions"])
    else:
        allowed = VALID_BRAND_ACTIONS - disabled
    langs = tuple(data.get("supported_languages") or ("en", "hi", "hinglish", "ta"))
    policy = BrandPolicy(
        brand_id=str(data.get("brand_id") or "").strip(),
        display_name=str(data.get("display_name") or "").strip(),
        supported_languages=langs,
        tone=str(data.get("tone") or "polite").strip().lower(),
        allowed_actions=allowed,
        disabled_actions=disabled,
    )
    return validate_brand_config(policy)


def load_brand_policies(raw_json: str | None = None) -> dict[str, BrandPolicy]:
    """Return built-in policies merged with optional JSON overrides."""
    policies = dict(_BUILTIN_POLICIES)
    if raw_json and raw_json.strip():
        parsed = json.loads(raw_json)
        if not isinstance(parsed, dict):
            raise ValueError("BRAND_POLICIES_JSON must be a JSON object mapping brand keys to configs.")
        for key, val in parsed.items():
            policy = parse_brand_policy_dict(val)
            policies[_normalize_brand_key(key)] = policy
            policies[_normalize_brand_key(policy.brand_id)] = policy
    return policies


def get_brand_policy(
    brand_name: str | None,
    *,
    overrides: dict[str, BrandPolicy] | None = None,
) -> BrandPolicy:
    """Resolve a BrandPolicy by brand name, falling back safely to DEFAULT_BRAND_POLICY."""
    key = _normalize_brand_key(brand_name)
    if overrides and key in overrides:
        return overrides[key]
    if key in _BUILTIN_POLICIES:
        return _BUILTIN_POLICIES[key]
    if isinstance(brand_name, str) and brand_name.strip():
        return BrandPolicy(
            brand_id=key,
            display_name=brand_name.strip(),
            supported_languages=DEFAULT_BRAND_POLICY.supported_languages,
            tone=DEFAULT_BRAND_POLICY.tone,
            allowed_actions=DEFAULT_BRAND_POLICY.allowed_actions,
            disabled_actions=DEFAULT_BRAND_POLICY.disabled_actions,
        )
    return DEFAULT_BRAND_POLICY


def is_action_allowed(
    brand_name: str | None,
    action: str,
    *,
    overrides: dict[str, BrandPolicy] | None = None,
) -> bool:
    """Return True if the given action is permitted under the brand's policy."""
    if action == "opt_out":
        return True
    policy = get_brand_policy(brand_name, overrides=overrides)
    if action in policy.disabled_actions:
        return False
    return action in policy.allowed_actions


def resolve_brand_language(
    brand_name: str | None,
    requested_language: str,
    *,
    overrides: dict[str, BrandPolicy] | None = None,
) -> str:
    """Ensure the response language is supported by the brand policy (fallback to first supported)."""
    policy = get_brand_policy(brand_name, overrides=overrides)
    if requested_language in policy.supported_languages:
        return requested_language
    return "en" if "en" in policy.supported_languages else policy.supported_languages[0]
