from __future__ import annotations

from decimal import Decimal
from html import escape as html_escape

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import Settings
from .crypto_pay import FORBIDDEN_CODES, CryptoPayClient, CryptoPayError
from .db import utcnow
from .errors import AppError
from .locks import WRITE_LOCK
from .models import CryptoInvoice, LedgerEntry, User, Withdrawal
from .money import format_micro, parse_usdt_micro
from .serializers import balance_text, serialize_withdrawal
from .telegram_bot import TelegramBotClient, TelegramError

# Максимум одной заявки на вывод — 10 000 USDT; минимум задаётся настройками (5 USDT).
MAX_WITHDRAWAL_MICRO = 10_000_000_000
RECENT_WITHDRAWALS_LIMIT = 8


def recent_user_withdrawals(
    db: Session, user_id: int, limit: int = RECENT_WITHDRAWALS_LIMIT
) -> list[dict]:
    """Последние заявки пользователя (для кошелька: статус и ссылка на чек)."""
    rows = db.scalars(
        select(Withdrawal)
        .where(Withdrawal.user_id == user_id)
        .order_by(Withdrawal.created_at.desc())
        .limit(limit)
    ).all()
    return [serialize_withdrawal(row) for row in rows]


def _notify_recipient(
    telegram: TelegramBotClient | None, user: User | None, withdrawal: Withdrawal
) -> bool:
    """Отправляет чек получателю в Telegram от имени бота (если аккаунт привязан)."""
    if telegram is None or not telegram.enabled or user is None or user.telegram_id is None:
        return False
    if not withdrawal.check_url:
        return False
    amount = format_micro(withdrawal.amount_micro)
    contact = html_escape(withdrawal.contact)
    text = (
        "💸 <b>Вывод USDT из Arena</b>\n\n"
        f"Сумма: <b>{amount} USDT</b>\n"
        f"Получатель: {contact}.\n\n"
        "Нажмите «Получить USDT» и активируйте чек в @CryptoBot — "
        "USDT сразу поступят на ваш баланс в CryptoBot."
    )
    try:
        telegram.send_message(
            user.telegram_id,
            text,
            button_text="💸 Получить USDT",
            button_url=withdrawal.check_url,
        )
        return True
    except TelegramError:
        # Чек уже создан; ссылка всё равно доступна пользователю в кошельке.
        return False


def _is_method_forbidden(exc: CryptoPayError) -> bool:
    """Метод создания чеков выключен/запрещён для приложения целиком (обычно HTTP 403)."""
    code = (getattr(exc, "code", "") or "").upper()
    return getattr(exc, "http_status", 0) in (401, 403) or code in FORBIDDEN_CODES


# Подсказка администратору, если Crypto Pay запретил создание чеков (HTTP 403):
# обычно это выключенный раздел Checks в настройках безопасности приложения.
CHECKS_FORBIDDEN_HINT = (
    "Crypto Pay запретил создание чеков. Включите Checks в @CryptoBot → "
    "Crypto Pay → My Apps → ваше приложение → Security (и проверьте IP-ограничения)."
)


def _payout_error_details(exc: CryptoPayError) -> str:
    if _is_method_forbidden(exc):
        return f"{CHECKS_FORBIDDEN_HINT} ({exc})"
    return str(exc)


def _payout_with_check_locked(
    db: Session,
    settings: Settings,
    crypto: CryptoPayClient,
    withdrawal_id: str,
) -> None:
    """
    Создаёт чек Crypto Pay для pending-заявки. Вызывается только под WRITE_LOCK.
    При явном отказе Crypto Pay (например, username не найден) пробует чек без
    привязки: ссылка уйдёт только владельцу заявки. При неоднозначной ошибке
    (таймаут) повтор не делается — заявку разбирает администратор.
    """
    w = db.scalar(
        select(Withdrawal)
        .where(Withdrawal.id == withdrawal_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if w is None or w.status != "pending":
        return

    if not crypto.enabled:
        w.payout_error = "Crypto Pay не настроен — выплату выполнит администратор."
        db.commit()
        return

    amount = format_micro(w.amount_micro)
    username = w.contact.lstrip("@")
    result: dict | None = None
    error_text = ""
    try:
        result = crypto.create_check(
            asset=settings.crypto_asset, amount=amount, pin_to_username=username
        )
    except CryptoPayError as exc:
        if getattr(exc, "ambiguous", True):
            error_text = f"{exc}. Проверьте Crypto Pay перед повтором."
        elif _is_method_forbidden(exc):
            # Метод Checks выключен/запрещён: чек без привязки тоже не создастся.
            error_text = _payout_error_details(exc)
        else:
            # Явный отказ API (например, username не найден): чек точно не создан,
            # можно безопасно попробовать без привязки.
            try:
                result = crypto.create_check(asset=settings.crypto_asset, amount=amount)
            except CryptoPayError as exc2:
                error_text = _payout_error_details(exc2)

    if result is None:
        message = error_text or "неизвестная ошибка"
        w.payout_error = ("Не удалось создать чек: " + message)[:250]
        db.commit()
        return

    try:
        check_id = int(result["check_id"])
        check_url = str(result.get("bot_check_url") or "").strip()
        if not check_url:
            raise KeyError("bot_check_url")
    except (KeyError, TypeError, ValueError):
        # Чек мог создаться в Crypto Pay — не помечаем выплаченным, но и не повторяем сами.
        w.payout_error = (
            "Crypto Pay вернул неполные данные чека. Проверьте приложение Crypto Pay перед повтором."
        )[:250]
        db.commit()
        return

    w.check_id = check_id
    w.check_url = check_url
    w.status = "paid"
    w.method = "check"
    w.payout_error = None
    w.paid_at = utcnow()
    db.commit()


def create_withdrawal(
    db: Session,
    settings: Settings,
    crypto: CryptoPayClient,
    telegram: TelegramBotClient | None,
    user: User,
    *,
    amount: Decimal,
    contact: str,
    request_id: str,
) -> dict:
    """
    Заявка на вывод: резервирует баланс, затем бот сразу создаёт чек Crypto Pay
    и отправляет его получателю в Telegram. Если чек создать не удалось, заявка
    остаётся pending — администратор завершит её вручную или отменит с возвратом.
    """
    if not settings.withdrawals_enabled:
        raise AppError("Вывод временно недоступен.", "withdrawals_disabled", 503)

    amount_micro = parse_usdt_micro(
        amount,
        min_micro=settings.min_withdrawal_micro,
        max_micro=MAX_WITHDRAWAL_MICRO,
        field="Сумма вывода",
    )
    contact = (contact or "").strip()
    key = str(request_id)
    user_id = user.id

    with WRITE_LOCK:
        db.expire_all()
        locked = db.scalar(
            select(User)
            .where(User.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        previous = db.scalar(
            select(Withdrawal)
            .where(Withdrawal.id == key)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if previous is not None:
            if (
                previous.user_id != user_id
                or previous.amount_micro != amount_micro
                or previous.contact != contact
            ):
                raise AppError("Идентификатор заявки уже использован.", "withdrawal_conflict", 409)
            return {
                **serialize_withdrawal(previous),
                "balance": balance_text(locked) if locked else "0.00",
                "duplicate": True,
                "notified": False,
            }

        if locked is None or locked.balance_micro < amount_micro:
            raise AppError("Недостаточно средств.", "insufficient_funds", 400)

        locked.balance_micro -= amount_micro
        db.add(
            Withdrawal(
                id=key,
                user_id=user_id,
                amount_micro=amount_micro,
                contact=contact,
                status="pending",
            )
        )
        db.add(
            LedgerEntry(
                user_id=user_id,
                kind="withdrawal_hold",
                amount_micro=-amount_micro,
                balance_after_micro=locked.balance_micro,
                title="Заявка на вывод USDT",
                reference=f"withdrawal:{key}",
            )
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise AppError("Повторите запрос с тем же идентификатором.", "withdrawal_conflict", 409)

        _payout_with_check_locked(db, settings, crypto, withdrawal_id=key)

        db.expire_all()
        w = db.get(Withdrawal, key)
        owner = db.get(User, user_id)
        if w is None:  # pragma: no cover - защита от неконсистентного состояния
            raise AppError("Заявка не найдена.", "not_found", 404)

    # Уведомление в Telegram — вне блокировки: сеть не должна задерживать другие операции.
    notified = False
    if w.status == "paid":
        notified = _notify_recipient(telegram, owner, w)

    return {
        **serialize_withdrawal(w),
        "balance": balance_text(owner) if owner is not None else "0.00",
        "duplicate": False,
        "notified": notified,
    }


def admin_list_withdrawals(db: Session) -> dict:
    """Все заявки для админ-панели + суммарная комиссия сервиса с пополнений."""
    rows = db.execute(
        select(Withdrawal, User)
        .join(User, User.id == Withdrawal.user_id)
        .order_by(Withdrawal.created_at.desc())
        .limit(200)
    ).all()
    fees = db.scalar(
        select(func.coalesce(func.sum(CryptoInvoice.fee_micro), 0)).where(
            CryptoInvoice.credited_at.is_not(None)
        )
    )
    return {
        "withdrawals": [
            {
                **serialize_withdrawal(w),
                "telegram_id": u.telegram_id,
                "username": u.username,
                "first_name": u.first_name,
            }
            for w, u in rows
        ],
        "fees_collected": format_micro(int(fees or 0)),
    }


def admin_resolve_withdrawal(
    db: Session,
    settings: Settings,
    crypto: CryptoPayClient,
    telegram: TelegramBotClient | None,
    withdrawal_id: str,
    action: str,
) -> dict:
    """
    Действия администратора:
      paid   — отметить выплаченной вручную (если чек не создавался);
      cancel — отменить pending-заявку и вернуть сумму на баланс;
      retry  — повторить автоматическое создание чека для pending-заявки.
    Повторное действие идемпотентно.
    """
    if action not in ("paid", "cancel", "retry"):
        raise AppError("Неизвестное действие.", "invalid_action", 400)

    owner: User | None = None
    fresh: Withdrawal | None = None
    notify_after = False

    with WRITE_LOCK:
        db.expire_all()
        w = db.scalar(
            select(Withdrawal)
            .where(Withdrawal.id == withdrawal_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if w is None:
            raise AppError("Заявка не найдена.", "not_found", 404)

        if action == "retry":
            was_pending = w.status == "pending"
            if was_pending:
                _payout_with_check_locked(db, settings, crypto, withdrawal_id=withdrawal_id)
            elif w.status != "paid":
                raise AppError("Заявка уже обработана.", "withdrawal_closed", 409)
            db.expire_all()
            fresh = db.get(Withdrawal, withdrawal_id)
            if fresh is None:  # pragma: no cover
                raise AppError("Заявка не найдена.", "not_found", 404)
            # Уведомляем только при реальном переходе pending → paid, а не при повторе.
            notify_after = was_pending and fresh.status == "paid" and bool(fresh.check_url)
            owner = db.get(User, fresh.user_id)
            result = serialize_withdrawal(fresh)

        elif action == "paid":
            if w.status == "paid":
                return serialize_withdrawal(w)
            if w.status != "pending":
                raise AppError("Заявка уже обработана.", "withdrawal_closed", 409)
            w.status = "paid"
            w.method = "manual"
            w.paid_at = utcnow()
            w.payout_error = None
            db.commit()
            db.expire_all()
            fresh = db.get(Withdrawal, withdrawal_id)
            result = serialize_withdrawal(fresh or w)

        else:  # cancel
            if w.status == "cancelled":
                return serialize_withdrawal(w)
            if w.status != "pending":
                raise AppError("Заявка уже обработана.", "withdrawal_closed", 409)
            target = db.scalar(
                select(User)
                .where(User.id == w.user_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if target is None:
                raise AppError("Пользователь не найден.", "user_not_found", 404)
            target.balance_micro += w.amount_micro
            db.add(
                LedgerEntry(
                    user_id=target.id,
                    kind="withdrawal_refund",
                    amount_micro=w.amount_micro,
                    balance_after_micro=target.balance_micro,
                    title="Возврат отменённой заявки",
                    reference=f"withdrawal:{w.id}:refund",
                )
            )
            w.status = "cancelled"
            w.paid_at = None
            w.payout_error = None
            db.commit()
            db.expire_all()
            fresh = db.get(Withdrawal, withdrawal_id)
            result = serialize_withdrawal(fresh or w)

    if notify_after and fresh is not None and owner is not None:
        _notify_recipient(telegram, owner, fresh)
    return result
