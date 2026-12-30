from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from .config import MICRO
from .db import isoformat
from .models import (
    Arena,
    ArenaParticipant,
    CryptoInvoice,
    LedgerEntry,
    User,
    Withdrawal,
)


def full_name(user: User) -> str:
    parts = [part.strip() for part in (user.first_name, user.last_name) if part and part.strip()]
    return " ".join(parts) or "Гость"


def serialize_user(user: User) -> dict:
    return {
        "first_name": user.first_name,
        "last_name": user.last_name,
        "username": user.username,
        "photo_url": user.photo_url,
        "telegram_linked": user.telegram_id is not None,
    }


def balance_text(user: User) -> str:
    return f"{Decimal(user.balance_micro) / MICRO:.2f}"


def serialize_participant(participant: ArenaParticipant, pool_micro: int, current_user_id: int) -> dict:
    stake = participant.stake_micro
    chance = 0.0
    if pool_micro > 0:
        chance = float(
            (Decimal(stake) * Decimal(100) / Decimal(pool_micro)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )
    return {
        "name": full_name(participant.user),
        "username": participant.user.username,
        "photo_url": participant.user.photo_url,
        "stake": f"{Decimal(stake) / MICRO:.2f}",
        "chance": chance,
        "is_me": participant.user_id == current_user_id,
    }


def serialize_arena(
    arena: Arena,
    current_user_id: int,
    *,
    stake_multiplier: int,
    max_stake_micro: int,
) -> dict:
    participants = list(arena.participants)

    winner_payload = None
    if arena.winner is not None:
        # Номер сегмента на колесе: участники идут в порядке входа (как в participants).
        winner_index = next(
            (
                index
                for index, participant in enumerate(participants)
                if participant.user_id == arena.winner_id
            ),
            None,
        )
        winner_payload = {
            "name": full_name(arena.winner),
            "username": arena.winner.username,
            "photo_url": arena.winner.photo_url,
            "stake": f"{Decimal(arena.winner_stake_micro or 0) / MICRO:.2f}",
            "is_me": arena.winner.id == current_user_id,
            "index": winner_index,
        }

    effective_max = min(arena.min_stake_micro * stake_multiplier, max_stake_micro)

    return {
        "id": arena.id,
        "title": arena.title,
        "status": arena.status,
        "min_stake": f"{Decimal(arena.min_stake_micro) / MICRO:.2f}",
        "max_stake": f"{Decimal(effective_max) / MICRO:.2f}",
        "max_players": arena.max_players,
        "players_count": len(participants),
        "prize_pool": f"{Decimal(arena.prize_pool_micro) / MICRO:.2f}",
        "participants": [
            serialize_participant(participant, arena.prize_pool_micro, current_user_id)
            for participant in participants
        ],
        "winner": winner_payload,
        "is_seed": arena.is_seed,
        "created_by_me": arena.created_by_id == current_user_id,
        "created_at": isoformat(arena.created_at),
        "starts_at": isoformat(arena.starts_at),
        "finished_at": isoformat(arena.finished_at),
    }


def serialize_transaction(entry: LedgerEntry) -> dict:
    return {
        "id": entry.id,
        "kind": entry.kind,
        "amount": f"{Decimal(entry.amount_micro) / MICRO:.2f}",
        "title": entry.title,
        "created_at": isoformat(entry.created_at),
    }


def serialize_invoice(invoice: CryptoInvoice) -> dict:
    credit_micro = invoice.credit_micro if invoice.credit_micro is not None else invoice.amount_micro
    fee_micro = invoice.fee_micro or 0
    return {
        "id": invoice.id,
        "status": invoice.status,
        "asset": invoice.asset,
        # amount — сумма пополнения (зачисляется на баланс),
        # pay_amount — сколько платить в Crypto Pay (сумма + комиссия), fee — комиссия сервиса.
        "amount": f"{Decimal(credit_micro) / MICRO:.2f}",
        "fee": f"{Decimal(fee_micro) / MICRO:.2f}",
        "pay_amount": f"{Decimal(invoice.amount_micro) / MICRO:.2f}",
        "pay_url": invoice.pay_url,
        "bot_invoice_url": invoice.bot_invoice_url,
        "mini_app_invoice_url": invoice.mini_app_invoice_url,
        "web_app_invoice_url": invoice.web_app_invoice_url,
        "credited": invoice.credited_at is not None,
        "created_at": isoformat(invoice.created_at),
        "paid_at": isoformat(invoice.paid_at),
    }


def serialize_withdrawal(withdrawal: Withdrawal) -> dict:
    """Заявка на вывод для владельца или админа (без персональных данных)."""
    return {
        "id": withdrawal.id,
        "amount": f"{Decimal(withdrawal.amount_micro) / MICRO:.2f}",
        "contact": withdrawal.contact,
        "status": withdrawal.status,
        "method": withdrawal.method,
        "check_url": withdrawal.check_url,
        "payout_error": withdrawal.payout_error,
        "created_at": isoformat(withdrawal.created_at),
        "paid_at": isoformat(withdrawal.paid_at),
    }
