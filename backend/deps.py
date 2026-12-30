from __future__ import annotations

from collections.abc import Generator

from fastapi import Request
from sqlalchemy.orm import Session

from .config import Settings
from .crypto_pay import CryptoPayClient
from .telegram_bot import TelegramBotClient


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Generator[Session, None, None]:
    db: Session = request.app.state.SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_crypto(request: Request) -> CryptoPayClient:
    return request.app.state.crypto


def get_telegram(request: Request) -> TelegramBotClient:
    return request.app.state.telegram
