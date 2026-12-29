from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime, timezone
from urllib.parse import parse_qsl

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .deps import get_db, get_settings
from .errors import AppError
from .models import User


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def clean_text(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(str(value).split()).strip()
    if not cleaned:
        return None
    return cleaned[:limit]


def clean_username(value: str | None) -> str | None:
    cleaned = clean_text(value, 64)
    if cleaned is None:
        return None
    return cleaned.lstrip("@") or None


def clean_photo_url(value: str | None) -> str | None:
    cleaned = clean_text(value, 512)
    if cleaned is None:
        return None
    if not (cleaned.startswith("https://") or cleaned.startswith("http://")):
        return None
    return cleaned


def apply_profile(user: User, data: dict) -> None:
    first_name = clean_text(data.get("first_name"), 64)
    user.first_name = first_name or "Гость"
    user.last_name = clean_text(data.get("last_name"), 64)
    user.username = clean_username(data.get("username"))
    user.photo_url = clean_photo_url(data.get("photo_url"))


def create_guest_user(db: Session, profile: dict) -> tuple[User, str]:
    token = generate_token()
    user = User(token_hash=hash_token(token), first_name="Гость")
    apply_profile(user, profile)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user, token


def verify_telegram_init_data(init_data: str, bot_token: str, max_age_seconds: int) -> dict:
    if not bot_token:
        raise AppError(
            "Вход через Telegram не настроен: не задан BOT_TOKEN.",
            "telegram_auth_disabled",
            503,
        )

    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
    except ValueError as exc:
        raise AppError("Некорректные данные Telegram.", "invalid_init_data", 401) from exc

    given_hash = None
    check_pairs: list[tuple[str, str]] = []
    for key, value in pairs:
        if key == "hash":
            given_hash = value
        else:
            check_pairs.append((key, value))

    if not given_hash:
        raise AppError("В данных Telegram нет подписи.", "invalid_init_data", 401)

    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(check_pairs, key=lambda item: item[0])
    )
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calculated = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(calculated, given_hash):
        raise AppError("Подпись Telegram не совпала.", "invalid_init_data", 401)

    values = dict(pairs)
    try:
        auth_date = int(values.get("auth_date", "0"))
    except ValueError as exc:
        raise AppError("Некорректная дата авторизации Telegram.", "invalid_init_data", 401) from exc

    now = int(datetime.now(timezone.utc).timestamp())
    if max_age_seconds > 0 and now - auth_date > max_age_seconds:
        raise AppError(
            "Сессия Telegram устарела. Закройте и заново откройте Mini App.",
            "init_data_expired",
            401,
        )
    if auth_date > now + 120:
        raise AppError("Некорректная дата авторизации Telegram.", "invalid_init_data", 401)

    try:
        user_data = json.loads(values.get("user", ""))
    except (json.JSONDecodeError, TypeError) as exc:
        raise AppError("В данных Telegram нет пользователя.", "invalid_init_data", 401) from exc

    if not isinstance(user_data, dict) or "id" not in user_data:
        raise AppError("В данных Telegram нет пользователя.", "invalid_init_data", 401)

    try:
        telegram_id = int(user_data["id"])
    except (TypeError, ValueError) as exc:
        raise AppError("Некорректный ID пользователя Telegram.", "invalid_init_data", 401) from exc

    return {
        "id": telegram_id,
        "first_name": user_data.get("first_name"),
        "last_name": user_data.get("last_name"),
        "username": user_data.get("username"),
        "photo_url": user_data.get("photo_url"),
    }


def login_telegram_user(
    db: Session,
    *,
    init_data: str,
    bot_token: str,
    max_age_seconds: int,
    current_user: User | None,
) -> tuple[User, str]:
    telegram_user = verify_telegram_init_data(init_data, bot_token, max_age_seconds)
    telegram_id = telegram_user["id"]

    existing = db.scalar(select(User).where(User.telegram_id == telegram_id))
    if existing is not None:
        target = existing
    elif current_user is not None and current_user.telegram_id is None:
        target = current_user
        target.telegram_id = telegram_id
    else:
        target = User(telegram_id=telegram_id, token_hash="", first_name="Гость")
        db.add(target)

    apply_profile(target, telegram_user)
    token = generate_token()
    target.token_hash = hash_token(token)
    db.commit()
    db.refresh(target)
    return target, token


def get_optional_user(
    authorization: str | None,
    db: Session,
) -> User | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    token = authorization[7:].strip()
    if not token:
        return None
    return db.scalar(select(User).where(User.token_hash == hash_token(token)))


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
    _settings: Settings = Depends(get_settings),
) -> User:
    user = get_optional_user(authorization, db)
    if user is None:
        raise HTTPException(status_code=401, detail="Требуется авторизация.")
    return user
