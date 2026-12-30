from __future__ import annotations

import uuid
from datetime import timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import MICRO, Settings
from .crypto_pay import CryptoPayClient, CryptoPayError
from .db import utcnow
from .errors import AppError
from .locks import WRITE_LOCK
from .models import CryptoInvoice, LedgerEntry, User
from .money import format_micro, parse_usdt_micro
from .serializers import serialize_invoice

# Шаг округления комиссии — 1 цент (0.01 USDT) в micro-единицах.
CENT_MICRO = 10_000


def invoice_credit_micro(invoice: CryptoInvoice) -> int:
    """Сколько зачисляется пользователю: сумма без комиссии (для старых счетов — вся сумма)."""
    if invoice.credit_micro is None:
        return invoice.amount_micro
    return invoice.credit_micro


def invoice_fee_micro(invoice: CryptoInvoice) -> int:
    """Комиссия сервиса с этого счёта (0 для старых счетов без комиссии)."""
    return invoice.fee_micro or 0


def compute_deposit_fee_micro(amount_micro: int, percent: Decimal) -> int:
    """
    Комиссия сервиса с пополнения: процент от суммы, округлённый до цента
    (половина цента — вверх). При 0% комиссии — 0.
    """
    if percent <= 0 or amount_micro <= 0:
        return 0
    raw_micro = Decimal(amount_micro) * Decimal(percent) / Decimal(100)
    # Считаем в целых центах (1 цент = CENT_MICRO micro-единиц) и округляем половину вверх.
    cents = (raw_micro / Decimal(CENT_MICRO)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(cents) * CENT_MICRO


def _credit_invoice_and_ledger(db: Session, invoice_id: str) -> tuple[CryptoInvoice, User]:
    """Идемпотентно зачисляет оплаченный счёт и пишет запись в историю."""
    with WRITE_LOCK:
        db.expire_all()
        invoice = db.scalar(
            select(CryptoInvoice).where(CryptoInvoice.id == invoice_id).with_for_update()
        )
        if invoice is None:
            raise AppError("Счёт не найден.", "invoice_not_found", 404)

        user = db.scalar(select(User).where(User.id == invoice.user_id).with_for_update())
        if user is None:
            raise AppError("Пользователь не найден.", "user_not_found", 404)

        if invoice.credited_at is not None:
            return invoice, user

        now = utcnow()
        invoice.status = "paid"
        invoice.paid_at = invoice.paid_at or now
        invoice.credited_at = now
        credit_micro = invoice_credit_micro(invoice)
        user.balance_micro += credit_micro
        db.add(
            LedgerEntry(
                user_id=user.id,
                kind="deposit",
                amount_micro=credit_micro,
                balance_after_micro=user.balance_micro,
                title="Пополнение Crypto Pay",
                reference=f"invoice:{invoice.id}",
                created_at=now,
            )
        )
        db.commit()
        db.refresh(invoice)
        db.refresh(user)
        return invoice, user


def _sync_active_invoices(
    db: Session,
    crypto: CryptoPayClient,
    user_id: int,
    ttl_seconds: int,
    *,
    invoice_ids: list[int] | None = None,
) -> None:
    """
    Сверяет активные счета пользователя с Crypto Pay: оплаченные зачисляет,
    просроченные помечает. Старые счета тоже проверяются, поэтому оплата
    любого выставленного счёта будет зачислена.
    """
    if not crypto.enabled:
        return

    statement = select(CryptoInvoice).where(
        CryptoInvoice.user_id == user_id,
        CryptoInvoice.status == "active",
        CryptoInvoice.credited_at.is_(None),
        CryptoInvoice.crypto_invoice_id.is_not(None),
    )
    if invoice_ids is not None:
        statement = statement.where(CryptoInvoice.crypto_invoice_id.in_(invoice_ids))

    invoices = list(db.scalars(statement).all())
    ids = [int(inv.crypto_invoice_id) for inv in invoices if inv.crypto_invoice_id is not None]
    if not ids:
        return

    remote_items = crypto.get_invoices(ids)
    by_id = {int(item.get("invoice_id", 0) or 0): item for item in remote_items}
    statuses_changed = False
    now = utcnow()

    for inv in invoices:
        remote = by_id.get(int(inv.crypto_invoice_id or 0))
        if not remote:
            # Удалённые или потерянные Crypto Pay счета не возвращаются в списке.
            # Если срок счёта уже вышел, закрываем его локально, чтобы не ждать вечно.
            created = inv.created_at
            if created is not None:
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                if now - created > timedelta(seconds=ttl_seconds):
                    inv.status = "expired"
                    statuses_changed = True
            continue
        remote_status = str(remote.get("status") or "").lower()
        if remote_status == "paid":
            try:
                remote_asset = str(remote.get("asset") or "").upper()
                remote_amount = Decimal(str(remote.get("amount")))
                expected_amount = Decimal(inv.amount_micro) / MICRO
            except (InvalidOperation, ValueError):
                continue
            if remote_asset == inv.asset and remote_amount >= expected_amount:
                _credit_invoice_and_ledger(db, inv.id)
        elif remote_status in {"expired", "cancelled"}:
            inv.status = remote_status
            statuses_changed = True

    if statuses_changed:
        db.commit()


def reconcile_user_invoices(
    db: Session,
    settings: Settings,
    crypto: CryptoPayClient,
    user: User,
) -> None:
    """Тихо проверяет активные счета пользователя (например, при возврате в приложение)."""
    if not crypto.enabled:
        return
    try:
        _sync_active_invoices(db, crypto, user.id, settings.invoice_ttl_seconds)
    except CryptoPayError:
        return


def _check_result(db: Session, invoice_id: str, user_id: int) -> dict:
    db.expire_all()
    invoice = db.get(CryptoInvoice, invoice_id)
    if invoice is None:
        raise AppError("Счёт не найден.", "invoice_not_found", 404)
    user = db.get(User, user_id)
    if user is None:
        raise AppError("Пользователь не найден.", "user_not_found", 404)
    return {
        "invoice": serialize_invoice(invoice),
        "balance": format_micro(user.balance_micro),
    }


def _cancel_active_invoices(
    db: Session,
    crypto: CryptoPayClient,
    user_id: int,
    *,
    keep_invoice_id: str | None = None,
) -> None:
    """Отменяет неоплаченные счета, чтобы у пользователя оставался только актуальный счёт."""
    invoices = list(
        db.scalars(
            select(CryptoInvoice).where(
                CryptoInvoice.user_id == user_id,
                CryptoInvoice.status == "active",
                CryptoInvoice.credited_at.is_(None),
            )
        ).all()
    )
    changed = False
    for inv in invoices:
        if keep_invoice_id is not None and inv.id == keep_invoice_id:
            continue
        if inv.crypto_invoice_id is None:
            inv.status = "cancelled"
            changed = True
            continue
        try:
            deleted = crypto.delete_invoice(int(inv.crypto_invoice_id))
        except CryptoPayError:
            # Счёт могли только что оплатить или закрыть — оставляем активным,
            # следующая сверка сама разберётся с ним.
            continue
        if deleted:
            inv.status = "cancelled"
            changed = True
    if changed:
        db.commit()


def create_deposit(
    db: Session,
    settings: Settings,
    crypto: CryptoPayClient,
    user: User,
    amount: Decimal,
) -> dict:
    if not crypto.enabled:
        raise AppError(
            "Пополнение временно недоступно: платёжный модуль Crypto Pay не настроен.",
            "payments_disabled",
            503,
        )

    amount_micro = parse_usdt_micro(
        amount,
        min_micro=settings.min_deposit_micro,
        max_micro=settings.max_deposit_micro,
        field="Сумма пополнения",
    )
    user_id = user.id

    with WRITE_LOCK:
        db.expire_all()
        # Сначала тихо зачислим уже оплаченные счета, чтобы баланс в ответе был актуальным.
        reconcile_user_invoices(db, settings, crypto, db.get(User, user_id) or user)

        now = utcnow()
        active_count = len(
            db.scalars(
                select(CryptoInvoice.id).where(
                    CryptoInvoice.user_id == user_id,
                    CryptoInvoice.status == "active",
                    CryptoInvoice.credited_at.is_(None),
                    CryptoInvoice.created_at >= now - timedelta(seconds=settings.invoice_ttl_seconds),
                )
            ).all()
        )
        if active_count >= settings.max_active_invoices:
            raise AppError(
                "Слишком много неоплаченных счетов. Оплатите или дождитесь окончания действия предыдущих.",
                "too_many_invoices",
                429,
            )

        # Пользователь вводит сумму пополнения (credit) — она и зачислится на баланс.
        # Комиссия сервиса (1% по умолчанию) добавляется сверху к счёту Crypto Pay.
        credit_micro = amount_micro
        fee_micro = compute_deposit_fee_micro(credit_micro, settings.deposit_fee_percent)
        total_micro = credit_micro + fee_micro
        invoice = CryptoInvoice(
            id=uuid.uuid4().hex,
            user_id=user_id,
            asset=settings.crypto_asset,
            amount_micro=total_micro,
            credit_micro=credit_micro,
            fee_micro=fee_micro,
            status="creating",
        )
        db.add(invoice)
        db.commit()
        db.refresh(invoice)

        description = f"Пополнение Arena на {format_micro(credit_micro)} USDT"
        if fee_micro > 0:
            description += f" (включая комиссию сервиса {format_micro(fee_micro)} USDT)"
        try:
            result = crypto.create_invoice(
                asset=settings.crypto_asset,
                amount=format_micro(total_micro),
                description=description,
                payload=f"arena_deposit:{invoice.id}",
                expires_in=settings.invoice_ttl_seconds,
            )
        except CryptoPayError as exc:
            invoice.status = "failed"
            db.commit()
            raise AppError(
                "Не удалось создать счёт Crypto Pay. Попробуйте позже.",
                "crypto_pay_error",
                502,
            ) from exc

        try:
            invoice.crypto_invoice_id = int(result["invoice_id"])
            invoice.pay_url = str(result.get("pay_url") or "") or None
            invoice.bot_invoice_url = str(result.get("bot_invoice_url") or "") or None
            invoice.mini_app_invoice_url = str(result.get("mini_app_invoice_url") or "") or None
            invoice.web_app_invoice_url = str(result.get("web_app_invoice_url") or "") or None
            invoice.status = "active"
        except (KeyError, TypeError, ValueError) as exc:
            invoice.status = "failed"
            db.commit()
            raise AppError(
                "Crypto Pay вернул неполные данные счёта.",
                "crypto_pay_error",
                502,
            ) from exc

        db.commit()
        invoice_id = invoice.id

        # Новый счёт готов — старые неоплаченные счета отменяем в Crypto Pay и у себя.
        _cancel_active_invoices(db, crypto, user_id, keep_invoice_id=invoice_id)

        db.expire_all()
        fresh_invoice = db.get(CryptoInvoice, invoice_id)
        fresh_user = db.get(User, user_id)
        if fresh_invoice is None:  # pragma: no cover - защита от неконсистентного состояния
            raise AppError("Счёт не найден.", "invoice_not_found", 404)
        return {
            "invoice": serialize_invoice(fresh_invoice),
            "balance": format_micro(fresh_user.balance_micro if fresh_user else 0),
        }


def check_deposit(
    db: Session,
    settings: Settings,
    crypto: CryptoPayClient,
    user: User,
    invoice_id: str,
) -> dict:
    invoice = db.scalar(
        select(CryptoInvoice).where(
            CryptoInvoice.id == invoice_id,
            CryptoInvoice.user_id == user.id,
        )
    )
    if invoice is None:
        raise AppError("Счёт не найден.", "invoice_not_found", 404)

    if crypto.enabled:
        try:
            # Проверяем все активные счета пользователя: оплата старого счёта тоже зачислится.
            _sync_active_invoices(db, crypto, user.id, settings.invoice_ttl_seconds)
        except CryptoPayError as exc:
            raise AppError(
                "Не удалось проверить оплату в Crypto Pay. Попробуйте ещё раз.",
                "crypto_pay_error",
                502,
            ) from exc

    return _check_result(db, invoice.id, user.id)
