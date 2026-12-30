from __future__ import annotations

import re
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import ADMIN_TELEGRAM_ID
from .db import isoformat, utcnow
from .errors import AppError
from .locks import WRITE_LOCK
from .models import ChatMessage, User
from .serializers import full_name

MAX_CHAT_MESSAGE_LENGTH = 300
CHAT_DEFAULT_LIMIT = 80
CHAT_MAX_LIMIT = 100
# Ограничение от спама: не больше 5 сообщений за 10 секунд с одного аккаунта.
CHAT_RATE_LIMIT = 5
CHAT_RATE_WINDOW_SECONDS = 10


def clean_chat_text(raw: str) -> str:
    """Убирает управляющие символы и лишние пустые строки, сохраняя переносы и эмодзи."""
    text = str(raw).replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def serialize_chat_message(message: ChatMessage, author: User, current_user_id: int) -> dict:
    return {
        "id": message.id,
        "text": message.text,
        "created_at": isoformat(message.created_at),
        "author": {
            "name": full_name(author),
            "username": author.username,
            "photo_url": author.photo_url,
            "is_admin": author.telegram_id == ADMIN_TELEGRAM_ID,
        },
        "is_me": author.id == current_user_id,
    }


def list_chat_messages(
    db: Session,
    user: User,
    *,
    after_id: int | None = None,
    before_id: int | None = None,
    limit: int = CHAT_DEFAULT_LIMIT,
) -> dict:
    """Последние сообщения общего чата, newer after_id или более ранние before_id."""
    limit = max(1, min(CHAT_MAX_LIMIT, int(limit)))
    statement = (
        select(ChatMessage, User)
        .join(User, User.id == ChatMessage.user_id)
        .where(ChatMessage.deleted_at.is_(None))
    )
    if after_id is not None and after_id > 0:
        rows = list(
            db.execute(
                statement.where(ChatMessage.id > after_id)
                .order_by(ChatMessage.id.asc())
                .limit(limit + 1)
            ).all()
        )
        # Берём на одно сообщение больше, чтобы точно знать, есть ли продолжение.
        has_more = len(rows) > limit
        rows = rows[:limit]
    else:
        if before_id is not None and before_id > 0:
            statement = statement.where(ChatMessage.id < before_id)
        rows = list(
            db.execute(
                statement.order_by(ChatMessage.id.desc()).limit(limit + 1)
            ).all()
        )
        has_more = len(rows) > limit
        rows = rows[:limit]
        rows.reverse()
    return {
        "messages": [
            serialize_chat_message(message, author, user.id) for message, author in rows
        ],
        "server_time": isoformat(utcnow()),
        "max_length": MAX_CHAT_MESSAGE_LENGTH,
        "is_admin": user.telegram_id == ADMIN_TELEGRAM_ID,
        "has_more": has_more,
    }


def post_chat_message(db: Session, user: User, text: str) -> dict:
    """Публикует сообщение в общем чате с проверкой длины и ограничением частоты."""
    cleaned = clean_chat_text(text)
    if not cleaned:
        raise AppError("Сообщение не может быть пустым.", "chat_empty", 400)
    if len(cleaned) > MAX_CHAT_MESSAGE_LENGTH:
        raise AppError(
            f"Сообщение длиннее {MAX_CHAT_MESSAGE_LENGTH} символов.",
            "chat_too_long",
            400,
        )
    user_id = user.id
    now = utcnow()
    with WRITE_LOCK:
        db.expire_all()
        recent = db.scalar(
            select(func.count())
            .select_from(ChatMessage)
            .where(
                ChatMessage.user_id == user_id,
                ChatMessage.created_at >= now - timedelta(seconds=CHAT_RATE_WINDOW_SECONDS),
            )
        )
        if int(recent or 0) >= CHAT_RATE_LIMIT:
            raise AppError(
                "Слишком часто отправляете сообщения. Подождите пару секунд.",
                "chat_rate_limited",
                429,
            )
        message = ChatMessage(user_id=user_id, text=cleaned, created_at=now)
        db.add(message)
        db.commit()
        db.refresh(message)
    author = db.get(User, user_id) or user
    return {
        "message": serialize_chat_message(message, author, user_id),
        "server_time": isoformat(now),
    }


def delete_chat_message(db: Session, user: User, message_id: int) -> dict:
    """Мягкое удаление сообщения администратором (для всех пользователей)."""
    if user.telegram_id != ADMIN_TELEGRAM_ID:
        raise AppError("Доступ запрещён.", "forbidden", 403)
    with WRITE_LOCK:
        db.expire_all()
        message = db.get(ChatMessage, message_id)
        if message is None:
            raise AppError("Сообщение не найдено.", "chat_message_not_found", 404)
        if message.deleted_at is None:
            message.deleted_at = utcnow()
            message.deleted_by_id = user.id
            db.commit()
    return {"ok": True}
