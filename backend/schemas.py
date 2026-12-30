from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field


class GuestAuthRequest(BaseModel):
    first_name: str | None = Field(default=None, max_length=64)
    last_name: str | None = Field(default=None, max_length=64)
    username: str | None = Field(default=None, max_length=64)
    photo_url: str | None = Field(default=None, max_length=512)


class TelegramAuthRequest(BaseModel):
    init_data: str = Field(min_length=1, max_length=8192)


class CreateArenaRequest(BaseModel):
    title: str | None = Field(default=None, max_length=80)
    min_stake: Decimal
    max_players: int = Field(ge=2, le=8)
    stake: Decimal


class JoinArenaRequest(BaseModel):
    stake: Decimal


class WithdrawalRequest(BaseModel):
    amount: Decimal
    contact: str = Field(min_length=5, max_length=33, pattern=r'^@[A-Za-z0-9_]{5,32}$')
    request_id: UUID


class AdminCreditRequest(BaseModel):
    telegram_id: int = Field(gt=0)
    amount: Decimal
    request_id: UUID


class DepositRequest(BaseModel):
    amount: Decimal


class CaseOpenRequest(BaseModel):
    request_id: UUID


class ChatMessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=300)
