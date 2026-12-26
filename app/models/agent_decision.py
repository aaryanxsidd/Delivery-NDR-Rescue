
from enum import Enum
from pydantic import BaseModel, Field
from typing import Optional


class ActionType(str, Enum):
    REATTEMPT = "reattempt"
    ADDRESS_UPDATE = "address_update"
    CHECK_SERVICEABILITY = "check_serviceability"
    PREPAID = "prepaid"
    RTO = "rto"
    OPT_OUT = "opt_out"
    NO_REPLY = "no_reply"
    CLOSE_POLITELY = "close_politely"
    REDIRECT = "redirect"
    NO_PROMISE = "no_promise"


class AgentDecision(BaseModel):
    action: ActionType

    response: str = Field(
        description="Message to send to the customer"
    )

    language: str = Field(
        description="Customer's preferred language"
    )

    date: Optional[str] = None
    slot: Optional[str] = None

    line1: Optional[str] = None
    landmark: Optional[str] = None
    city: Optional[str] = None
    pincode: Optional[str] = None

    reason: Optional[str] = None
