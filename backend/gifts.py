from __future__ import annotations

import hashlib
import json
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import MICRO, Settings
from .db import isoformat, utcnow
from .errors import AppError
from .locks import WRITE_LOCK
from .models import GiftCode, GiftCredit, LedgerEntry, User
from .money import format_micro
from .telegram_bot import TelegramBotClient, TelegramError
from .wallet import CENT_MICRO, compute_deposit_fee_micro

# Код в комментарии к подарку: 8 цифр, только цифры.
GIFT_CODE_MIN = 10_000_000
GIFT_CODE_MAX = 100_000_000
GIFT_CODE_PATTERN = re.compile(r"^\d{8}$")
# Сколько страниц подарков максимум смотрим за одну проверку (по 100 подарков).
MAX_GIFT_PAGES = 5
GIFT_PAGE_LIMIT = 100
# Допустимое расхождение часов между Telegram и сервером при проверке даты подарка.
GIFT_CLOCK_SKEW_SECONDS = 120
# Сколько последних зачислений показывать в кошельке.
RECENT_GIFT_CREDITS_LIMIT = 10


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _gift_api_unavailable() -> AppError:
    return AppError(
        "Оплата подарками временно недоступна: не настроен приём подарков на сервере.",
        "gift_payments_disabled",
        503,
    )


def _ensure_gift_available(settings: Settings, telegram: TelegramBotClient | None) -> None:
    if not settings.gift_enabled or telegram is None or not getattr(telegram, "enabled", False):
        raise _gift_api_unavailable()


def _require_telegram_user(user: User) -> int:
    if user.telegram_id is None:
        raise AppError(
            "Оплата подарками доступна после входа через Telegram: откройте Arena внутри Telegram.",
            "telegram_required",
            400,
        )
    return int(user.telegram_id)


def serialize_gift_code(row: GiftCode) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "status": row.status,
        "created_at": isoformat(row.created_at),
        "expires_at": isoformat(row.expires_at),
    }


def serialize_gift_credit(row: GiftCredit) -> dict:
    sent_at = datetime.fromtimestamp(int(row.send_date), tz=timezone.utc)
    return {
        "id": row.id,
        "gift_id": row.gift_id,
        "emoji": row.gift_emoji,
        "stars": int(row.star_count),
        "gross": format_micro(row.gross_micro),
        "fee": format_micro(row.fee_micro),
        "credit": format_micro(row.credit_micro),
        "send_date": isoformat(sent_at),
        "created_at": isoformat(row.created_at),
    }


def _expire_user_codes(db: Session, user_id: int, now: datetime) -> bool:
    rows = list(
        db.scalars(
            select(GiftCode).where(
                GiftCode.user_id == user_id,
                GiftCode.status == "active",
                GiftCode.expires_at <= now,
            )
        ).all()
    )
    for row in rows:
        row.status = "expired"
    return bool(rows)


def _active_code(db: Session, user_id: int, now: datetime) -> GiftCode | None:
    return db.scalar(
        select(GiftCode)
        .where(
            GiftCode.user_id == user_id,
            GiftCode.status == "active",
            GiftCode.expires_at > now,
        )
        .order_by(GiftCode.created_at.desc(), GiftCode.id.desc())
    )


def build_gift_state(
    db: Session, settings: Settings, user: User, *, now: datetime | None = None
) -> dict:
    """Состояние оплаты подарками для кошелька: код, курс, последние зачисления."""
    now = now or utcnow()
    if _expire_user_codes(db, user.id, now):
        db.commit()
    active = _active_code(db, user.id, now)
    credits = list(
        db.scalars(
            select(GiftCredit)
            .where(GiftCredit.user_id == user.id)
            .order_by(GiftCredit.id.desc())
            .limit(RECENT_GIFT_CREDITS_LIMIT)
        ).all()
    )
    return {
        "enabled": settings.gift_enabled,
        "linked": user.telegram_id is not None,
        "target": settings.gift_target.strip() or None,
        "target_username": settings.gift_target_username_display,
        "stars_per_usdt": float(settings.gift_stars_per_usdt),
        "fee_percent": float(settings.deposit_fee_percent),
        "active_code": serialize_gift_code(active) if active is not None else None,
        "recent_credits": [serialize_gift_credit(item) for item in credits],
    }


def _generate_unique_code(db: Session) -> str:
    for _ in range(20):
        code = str(secrets.randbelow(GIFT_CODE_MAX - GIFT_CODE_MIN) + GIFT_CODE_MIN)
        if db.scalar(select(GiftCode.id).where(GiftCode.code == code)) is None:
            return code
    raise AppError("Не удалось создать код. Попробуйте ещё раз.", "gift_code_error", 503)


def create_gift_code(db: Session, settings: Settings, user: User) -> dict:
    """Выдаёт пользователю цифровой код для комментария к подарку (или возвращает активный)."""
    if not settings.gift_enabled:
        raise _gift_api_unavailable()
    telegram_id = _require_telegram_user(user)
    del telegram_id  # проверка привязки к Telegram; сам ID нужен только при проверке подарка
    user_id = user.id
    now = utcnow()

    created = False
    with WRITE_LOCK:
        db.expire_all()
        changed = _expire_user_codes(db, user_id, now)
        existing = _active_code(db, user_id, now)
        if existing is None:
            code_row = GiftCode(
                id=uuid.uuid4().hex,
                user_id=user_id,
                code=_generate_unique_code(db),
                status="active",
                created_at=now,
                expires_at=now + timedelta(seconds=settings.gift_code_ttl_seconds),
            )
            db.add(code_row)
            created = True
        if changed or created:
            try:
                db.commit()
            except IntegrityError as exc:
                db.rollback()
                raise AppError(
                    "Не удалось создать код. Попробуйте ещё раз.", "gift_code_error", 409
                ) from exc

    db.expire_all()
    fresh_user = db.get(User, user_id)
    if fresh_user is None:
        raise AppError("Пользователь не найден.", "user_not_found", 404)
    state = build_gift_state(db, settings, fresh_user, now=now)
    return {**state, "created": created}


def _fetch_target_gifts(telegram: TelegramBotClient, target: str) -> list[dict]:
    """Забирает подарки целевого аккаунта (пользователя или канала) из Telegram Bot API."""
    target = target.strip()
    if not target:
        raise _gift_api_unavailable()
    is_chat = target.startswith("@") or target.startswith("-")
    user_id = None
    if not is_chat:
        try:
            user_id = int(target)
        except ValueError as exc:
            raise _gift_api_unavailable() from exc

    items: list[dict] = []
    offset = ""
    seen_offsets: set[str] = set()
    for _ in range(MAX_GIFT_PAGES):
        if is_chat:
            page = telegram.get_chat_gifts(target, offset=offset, limit=GIFT_PAGE_LIMIT)
        else:
            page = telegram.get_user_gifts(int(user_id or 0), offset=offset, limit=GIFT_PAGE_LIMIT)
        page_items = page.get("gifts") if isinstance(page, dict) else None
        if isinstance(page_items, list):
            items.extend(item for item in page_items if isinstance(item, dict))
        next_offset = page.get("next_offset") if isinstance(page, dict) else None
        if not isinstance(next_offset, str) or not next_offset or next_offset in seen_offsets:
            break
        seen_offsets.add(next_offset)
        offset = next_offset
    return items


def _gift_matches(
    item: dict,
    *,
    code_re: re.Pattern[str],
    sender_telegram_id: int,
    issued_at: datetime,
    now: datetime,
) -> bool:
    """Подходит ли подарок: регулярный, не возвращён, от нужного пользователя, с кодом и после выдачи кода."""
    if item.get("type") != "regular" or item.get("was_refunded"):
        return False
    sender = item.get("sender_user")
    if not isinstance(sender, dict):
        return False
    try:
        sender_id = int(sender.get("id") or 0)
    except (TypeError, ValueError):
        return False
    if sender_id != sender_telegram_id:
        return False
    text = item.get("text")
    if not isinstance(text, str) or not code_re.search(text):
        return False
    try:
        send_date = int(item.get("send_date") or 0)
    except (TypeError, ValueError):
        return False
    if send_date <= 0:
        return False
    # Подарок должен быть отправлен после выдачи кода (с поправкой на часы) и не из будущего.
    if send_date < int(issued_at.timestamp()) - GIFT_CLOCK_SKEW_SECONDS:
        return False
    if send_date > int(now.timestamp()) + GIFT_CLOCK_SKEW_SECONDS:
        return False
    gift = item.get("gift")
    if not isinstance(gift, dict):
        return False
    try:
        star_count = int(gift.get("star_count") or 0)
    except (TypeError, ValueError):
        return False
    return bool(gift.get("id")) and star_count > 0


def _gift_key(item: dict, sender_telegram_id: int) -> str:
    """
    Устойчивый отпечаток подарка: тип подарка, отправитель, дата отправки и комментарий.
    По нему один и тот же подарок нельзя зачислить повторно.
    """
    gift = item.get("gift") or {}
    sticker = gift.get("sticker") if isinstance(gift.get("sticker"), dict) else {}
    payload = {
        "gift_id": str(gift.get("id") or ""),
        "sticker": str(sticker.get("file_unique_id") or sticker.get("file_id") or ""),
        "sender": int(sender_telegram_id),
        "send_date": int(item.get("send_date") or 0),
        "text": str(item.get("text") or "").strip(),
        "owned_gift_id": str(item.get("owned_gift_id") or ""),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _gross_micro(star_count: int, stars_per_usdt: Decimal) -> int:
    """Стоимость подарка в micro-USDT, округлённая до цента (половина цента — вверх)."""
    rate = Decimal(stars_per_usdt)
    if rate <= 0:
        return 0
    cents = (
        (Decimal(star_count) * Decimal(MICRO) / rate) / Decimal(CENT_MICRO)
    ).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(cents) * CENT_MICRO


def check_gifts(
    db: Session,
    settings: Settings,
    telegram: TelegramBotClient | None,
    user: User,
) -> dict:
    """
    Проверяет подарки, полученные целевым аккаунтом: ищет новые подарки от этого
    пользователя с его кодом в комментарии и зачисляет их стоимость в USDT.
    Каждый подарок зачисляется один раз (уникальный отпечаток подарка).
    """
    _ensure_gift_available(settings, telegram)
    telegram_id = _require_telegram_user(user)
    assert telegram is not None  # проверено в _ensure_gift_available
    user_id = user.id
    now = utcnow()

    if _expire_user_codes(db, user_id, now):
        db.commit()
    code = _active_code(db, user_id, now)
    if code is None:
        has_old = db.scalar(select(GiftCode.id).where(GiftCode.user_id == user_id).limit(1))
        if has_old is not None:
            raise AppError(
                "Срок действия кода истёк. Получите новый код и отправьте подарок с ним.",
                "gift_code_expired",
                400,
            )
        raise AppError(
            "Сначала получите код и укажите его в комментарии к подарку.",
            "gift_code_missing",
            400,
        )

    code_snapshot = {
        "id": code.id,
        "code": code.code,
        "issued_at": _as_utc(code.created_at),
    }

    # Сеть — вне блокировки: запрос в Telegram не должен задерживать остальные операции.
    try:
        gifts = _fetch_target_gifts(telegram, settings.gift_target)
    except TelegramError as exc:
        raise AppError(
            "Не удалось проверить подарки в Telegram. Попробуйте ещё раз чуть позже.",
            "gift_check_failed",
            502,
        ) from exc

    code_re = re.compile(rf"(?<!\d){re.escape(code_snapshot['code'])}(?!\d)")
    candidates: dict[str, dict] = {}
    for item in gifts:
        if not _gift_matches(
            item,
            code_re=code_re,
            sender_telegram_id=telegram_id,
            issued_at=code_snapshot["issued_at"],
            now=now,
        ):
            continue
        key = _gift_key(item, telegram_id)
        candidates.setdefault(key, item)

    if not candidates:
        raise AppError(
            f"Подарок с кодом {code_snapshot['code']} в комментарии не найден. "
            "Проверьте, что подарок отправлен на указанный аккаунт с вашего Telegram-аккаунта, "
            "и нажмите «Проверить» ещё раз.",
            "gift_not_found",
            404,
        )

    existing = set(
        db.scalars(
            select(GiftCredit.gift_key).where(GiftCredit.gift_key.in_(list(candidates.keys())))
        ).all()
    )
    if len(existing) >= len(candidates):
        raise AppError(
            "Этот подарок уже зачислен. Новых подарков с этим кодом не найдено.",
            "gift_already_credited",
            409,
        )

    credited_payloads: list[dict] = []
    total_credit = 0
    total_gross = 0
    total_fee = 0
    total_stars = 0

    with WRITE_LOCK:
        db.expire_all()
        locked_user = db.scalar(
            select(User)
            .where(User.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        locked_code = db.scalar(
            select(GiftCode)
            .where(GiftCode.id == code_snapshot["id"])
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked_user is None:
            raise AppError("Пользователь не найден.", "user_not_found", 404)
        lock_now = utcnow()
        if (
            locked_code is None
            or locked_code.status != "active"
            or _as_utc(locked_code.expires_at) <= lock_now
        ):
            raise AppError(
                "Срок действия кода истёк. Получите новый код и отправьте подарок с ним.",
                "gift_code_expired",
                400,
            )

        again_existing = set(
            db.scalars(
                select(GiftCredit.gift_key).where(
                    GiftCredit.gift_key.in_(list(candidates.keys()))
                )
            ).all()
        )
        fresh_keys = [key for key in candidates if key not in again_existing]
        if not fresh_keys:
            raise AppError(
                "Этот подарок уже зачислен. Новых подарков с этим кодом не найдено.",
                "gift_already_credited",
                409,
            )

        rows_to_add: list[tuple[GiftCredit, dict]] = []
        for key in fresh_keys:
            item = candidates[key]
            gift = item["gift"]
            star_count = int(gift.get("star_count") or 0)
            gross_micro = _gross_micro(star_count, settings.gift_stars_per_usdt)
            if gross_micro <= 0:
                continue
            fee_micro = compute_deposit_fee_micro(gross_micro, settings.deposit_fee_percent)
            credit_micro = gross_micro - fee_micro
            if credit_micro <= 0:
                continue
            sticker = gift.get("sticker") if isinstance(gift.get("sticker"), dict) else {}
            emoji = sticker.get("emoji") if isinstance(sticker.get("emoji"), str) else None
            row = GiftCredit(
                user_id=locked_user.id,
                code_id=locked_code.id,
                gift_key=key,
                gift_id=str(gift.get("id"))[:64],
                gift_emoji=emoji[:16] if emoji else None,
                star_count=star_count,
                gross_micro=gross_micro,
                fee_micro=fee_micro,
                credit_micro=credit_micro,
                sender_telegram_id=telegram_id,
                send_date=int(item.get("send_date") or 0),
                created_at=lock_now,
            )
            rows_to_add.append((row, item))

        if not rows_to_add:
            raise AppError(
                "Стоимость подарка слишком мала для зачисления на баланс.",
                "gift_too_small",
                400,
            )

        for row, _item in rows_to_add:
            db.add(row)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise AppError(
                "Этот подарок уже зачислен. Обновите баланс.",
                "gift_already_credited",
                409,
            ) from exc

        for row, _item in rows_to_add:
            locked_user.balance_micro += row.credit_micro
            db.add(
                LedgerEntry(
                    user_id=locked_user.id,
                    kind="gift_deposit",
                    amount_micro=row.credit_micro,
                    balance_after_micro=locked_user.balance_micro,
                    title=f"Подарок в Telegram: {row.star_count} ⭐",
                    reference=f"gift:{row.gift_key[:40]}",
                    created_at=lock_now,
                )
            )
            credited_payloads.append(serialize_gift_credit(row))
            total_credit += row.credit_micro
            total_gross += row.gross_micro
            total_fee += row.fee_micro
            total_stars += row.star_count

        db.commit()

    db.expire_all()
    fresh_user = db.get(User, user_id)
    if fresh_user is None:  # pragma: no cover - защита от неконсистентного состояния
        raise AppError("Пользователь не найден.", "user_not_found", 404)
    state = build_gift_state(db, settings, fresh_user)
    return {
        **state,
        "credited": True,
        "amount": format_micro(total_credit),
        "gross": format_micro(total_gross),
        "fee": format_micro(total_fee),
        "stars": total_stars,
        "credits": credited_payloads,
        "balance": format_micro(fresh_user.balance_micro),
    }
