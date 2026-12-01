from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.domain.verdict import MAX_GROUPS, MAX_SAMPLES


SLUG = r"^[A-Za-z0-9._-]+$"


class SessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: UUID
    quota: int = Field(4, ge=1, le=50)


class GroupReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=48, pattern=SLUG)
    members: list[str] = Field(min_length=1, max_length=MAX_SAMPLES)
    defective: int = Field(ge=0)


class ReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    groups: list[GroupReport] = Field(min_length=1, max_length=MAX_GROUPS)


class CorrectInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    defective: int = Field(ge=0)


class ReceiptInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sample_id: str = Field(min_length=1, max_length=48, pattern=SLUG)
    defective: bool


class IntervalOut(BaseModel):
    lower: int
    upper: int
    width: int


class SessionItem(BaseModel):
    id: UUID
    run_id: UUID
    state: str
    quota: int
    ledger_seq: int
    open_checkouts: int
    created_at: datetime


class GroupState(BaseModel):
    key: str
    defective: int
    members: list[str]
    corrected: bool


class SessionDetail(SessionItem):
    interval: IntervalOut | None
    groups: list[GroupState]
    receipts: dict[str, bool]


class CheckoutOut(BaseModel):
    checkout_no: int
    sample_id: str
    status: str
    created_at: datetime
    returned_at: datetime | None
    snapshot: dict[str, Any]


class ReceiptOut(BaseModel):
    sample_id: str
    defective: bool
    reused: bool
    created_at: datetime


class LedgerItem(BaseModel):
    seq: int
    kind: str
    payload: dict[str, Any]
    created_at: datetime
