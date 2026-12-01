from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from src.enums import Role
from src.principal import current_user, require
from src.schemas.verdicts import (
    CheckoutOut,
    CorrectInput,
    LedgerItem,
    ReceiptInput,
    ReceiptOut,
    ReportInput,
    SessionCreate,
    SessionDetail,
    SessionItem,
)
from src.services import verdicts


router = APIRouter(prefix="/verdict-sessions", tags=["Verdict sessions"])

IDEMPOTENT = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)]


@router.post("", response_model=SessionDetail, status_code=201)
def create(data: SessionCreate, user=Depends(require(Role.ANALYST))):
    return verdicts.create(data, user["id"])


@router.get("", response_model=list[SessionItem])
def list_sessions(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return verdicts.list_sessions(limit, offset)


@router.get("/{session_id}", response_model=SessionDetail)
def detail(session_id: UUID, _user=Depends(current_user)):
    return verdicts.detail(session_id)


@router.post("/{session_id}/groups", response_model=SessionDetail)
def report(session_id: UUID, data: ReportInput, user=Depends(require(Role.ANALYST))):
    return verdicts.report(data, session_id, user["id"])


@router.put("/{session_id}/groups/{key}", response_model=SessionDetail)
def correct(session_id: UUID, key: str, data: CorrectInput, user=Depends(require(Role.ANALYST))):
    return verdicts.correct(session_id, key, data, user["id"])


@router.post("/{session_id}/checkouts", response_model=CheckoutOut, status_code=201)
def checkout(session_id: UUID, key: IDEMPOTENT = None, user=Depends(require(Role.ANALYST))):
    return verdicts.checkout(session_id, user["id"], key)


@router.get("/{session_id}/checkouts/{checkout_no}", response_model=CheckoutOut)
def readback(session_id: UUID, checkout_no: int, _user=Depends(current_user)):
    return verdicts.readback(session_id, checkout_no)


@router.post("/{session_id}/receipts", response_model=ReceiptOut, status_code=201)
def receipt(session_id: UUID, data: ReceiptInput, key: IDEMPOTENT = None, user=Depends(require(Role.ANALYST))):
    return verdicts.receipt(session_id, data, user["id"], key)


@router.get("/{session_id}/ledger", response_model=list[LedgerItem])
def ledger(
    session_id: UUID,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return verdicts.ledger(session_id, limit, offset)
