from __future__ import annotations

import secrets

from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import MICRO
from .db import isoformat, utcnow
from .errors import AppError
from .locks import WRITE_LOCK
from .models import CaseOpening, LedgerEntry, User
from .money import format_micro

CASE_ID = "valmorov"
CASE_TITLE = "Вальморов"
# Стоимость одного открытия — 1.00 USDT.
CASE_PRICE_MICRO = 1_000_000

# Призы кейса: (выплата в micro-USDT, вес). Вес — шанс в сотых долях процента
# (10 000 = 100%). Чем крупнее приз, тем меньше шанс; сумма весов — ровно 10 000.
# Ожидаемая выплата с одного открытия — 0.55 USDT (RTP 55%).
CASE_PRIZES: tuple[tuple[int, int], ...] = (
    (0, 2_500),            # ничего — 25.00%
    (200_000, 2_200),      # 0.20 USDT — 22.00%
    (400_000, 1_900),      # 0.40 USDT — 19.00%
    (800_000, 1_500),      # 0.80 USDT — 15.00%
    (1_000_000, 1_000),    # 1.00 USDT — 10.00%
    (2_000_000, 600),      # 2.00 USDT — 6.00%
    (3_000_000, 300),      # 3.00 USDT — 3.00%
)
TOTAL_WEIGHT = sum(weight for _payout, weight in CASE_PRIZES)
assert TOTAL_WEIGHT == 10_000


def _chance_percent(weight: int) -> float:
    return float(
        (Decimal(weight) * Decimal(100) / Decimal(TOTAL_WEIGHT)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    )


def serialize_case() -> dict:
    """Описание кейса для клиента: цена и реальные призы с шансами (без выдумок)."""
    return {
        "id": CASE_ID,
        "title": CASE_TITLE,
        "price": format_micro(CASE_PRICE_MICRO),
        "enabled": True,
        "prizes": [
            {
                "index": index,
                "payout": format_micro(payout_micro),
                "weight": weight,
                "chance": _chance_percent(weight),
            }
            for index, (payout_micro, weight) in enumerate(CASE_PRIZES)
        ],
    }


def list_cases() -> dict:
    return {"cases": [serialize_case()], "server_time": isoformat(utcnow())}


def pick_prize_index(ticket: int) -> int:
    """Взвешенный выбор приза: ticket из [0, TOTAL_WEIGHT). Чем больше вес, тем чаще приз."""
    cumulative = 0
    for index, (_payout_micro, weight) in enumerate(CASE_PRIZES):
        cumulative += weight
        if ticket < cumulative:
            return index
    return len(CASE_PRIZES) - 1  # pragma: no cover - защита от выхода за границы


def serialize_case_opening(opening: CaseOpening) -> dict:
    return {
        "id": opening.id,
        "case_id": opening.case_id,
        "price": format_micro(opening.price_micro),
        "payout": format_micro(opening.payout_micro),
        "prize_index": opening.prize_index,
        "created_at": isoformat(opening.created_at),
    }


def open_case(
    db: Session,
    user: User,
    *,
    case_id: str,
    request_id: str | UUID,
) -> dict:
    """
    Открывает кейс за CASE_PRICE_MICRO: списывает цену, выбирает приз криптостойким
    генератором и зачисляет выплату (если она не нулевая) одной транзакцией.
    Идемпотентность по request_id: повтор с тем же id возвращает тот же результат
    (duplicate=True) и не списывает деньги второй раз.
    """
    if case_id != CASE_ID:
        raise AppError("Кейс не найден.", "case_not_found", 404)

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
            select(CaseOpening)
            .where(CaseOpening.id == key)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if previous is not None:
            if (
                previous.user_id != user_id
                or previous.case_id != CASE_ID
                or previous.price_micro != CASE_PRICE_MICRO
            ):
                raise AppError(
                    "Идентификатор операции уже использован.", "case_conflict", 409
                )
            return {
                "opening": serialize_case_opening(previous),
                "balance": format_micro(locked.balance_micro if locked is not None else 0),
                "duplicate": True,
                "server_time": isoformat(utcnow()),
            }

        if locked is None:
            raise AppError("Пользователь не найден.", "user_not_found", 404)
        if locked.balance_micro < CASE_PRICE_MICRO:
            raise AppError(
                "Недостаточно USDT на балансе. Пополните кошелёк, чтобы открыть кейс.",
                "insufficient_funds",
                400,
            )

        # Результат определяет сервер до анимации: лента лишь показывает выпавший приз.
        ticket = secrets.randbelow(TOTAL_WEIGHT)
        prize_index = pick_prize_index(ticket)
        payout_micro = CASE_PRIZES[prize_index][0]
        now = utcnow()

        locked.balance_micro -= CASE_PRICE_MICRO
        db.add(
            LedgerEntry(
                user_id=user_id,
                kind="case_open",
                amount_micro=-CASE_PRICE_MICRO,
                balance_after_micro=locked.balance_micro,
                title=f"Открытие кейса «{CASE_TITLE}»",
                reference=f"case:{key}",
                created_at=now,
            )
        )
        if payout_micro > 0:
            locked.balance_micro += payout_micro
            db.add(
                LedgerEntry(
                    user_id=user_id,
                    kind="case_win",
                    amount_micro=payout_micro,
                    balance_after_micro=locked.balance_micro,
                    title=f"Выигрыш в кейсе «{CASE_TITLE}»: {format_micro(payout_micro)} USDT",
                    reference=f"case:{key}:win",
                    created_at=now,
                )
            )
        opening = CaseOpening(
            id=key,
            user_id=user_id,
            case_id=CASE_ID,
            price_micro=CASE_PRICE_MICRO,
            payout_micro=payout_micro,
            prize_index=prize_index,
            roll=ticket,
            created_at=now,
        )
        db.add(opening)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise AppError(
                "Повторите запрос с тем же идентификатором.", "case_conflict", 409
            )

        return {
            "opening": serialize_case_opening(opening),
            "balance": format_micro(locked.balance_micro),
            "duplicate": False,
            "server_time": isoformat(now),
        }
