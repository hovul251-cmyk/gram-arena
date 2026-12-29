from __future__ import annotations

import math
import secrets
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from .config import MICRO, Settings
from .db import isoformat, utcnow
from .errors import AppError
from .locks import WRITE_LOCK
from .models import AppSetting, Arena, ArenaParticipant, LedgerEntry, User
from .money import format_micro, parse_usdt_micro
from .serializers import serialize_arena

# Ключ в app_settings: миграция на одну общую арену с фиксированными раундами.
SINGLE_ARENA_KEY = "single_round_arena_v1"
ARENA_TITLE = "Общая арена"


def max_join_stake_micro(min_stake_micro: int, settings: Settings) -> int:
    return min(min_stake_micro * settings.stake_multiplier, settings.max_stake_micro)


def _as_utc(value: datetime) -> datetime:
    """SQLite возвращает даты без часового пояса — считаем их UTC (так они и сохраняются)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def round_deadline(now: datetime, round_seconds: int) -> datetime:
    """
    Ближайшая граница раунда (UTC), кратная длительности раунда.
    Например, при раунде 30 секунд и времени 12:00:07 дедлайн — 12:00:30.
    """
    now = _as_utc(now)
    period = max(1, int(round_seconds))
    stamp = now.timestamp()
    next_ts = (math.floor(stamp / period) + 1) * period
    return datetime.fromtimestamp(next_ts, tz=timezone.utc)


def _arena_select():
    return select(Arena).options(
        joinedload(Arena.participants).joinedload(ArenaParticipant.user),
        joinedload(Arena.winner),
    )


def get_arena(db: Session, arena_id: int, *, fresh: bool = False) -> Arena | None:
    statement = _arena_select().where(Arena.id == arena_id)
    if fresh:
        statement = statement.execution_options(populate_existing=True)
    return db.scalars(statement).unique().first()


def _serialize(arena: Arena, user_id: int, settings: Settings) -> dict:
    return serialize_arena(
        arena,
        user_id,
        stake_multiplier=settings.stake_multiplier,
        max_stake_micro=settings.max_stake_micro,
    )


def _new_round_arena(db: Session, settings: Settings, now: datetime) -> Arena:
    """Создаёт новую открытую арену для следующего раунда."""
    arena = Arena(
        title=ARENA_TITLE,
        min_stake_micro=settings.min_arena_stake_micro,
        max_players=max(2, settings.arena_slots),
        prize_pool_micro=0,
        status="waiting",
        is_seed=True,
        created_at=now,
        starts_at=round_deadline(now, settings.arena_round_seconds),
    )
    db.add(arena)
    db.flush()
    return arena


def _refund_participant_locked(
    db: Session,
    arena: Arena,
    participant: ArenaParticipant,
    now: datetime,
    *,
    reason: str,
) -> None:
    """Возвращает ставку участника на баланс и пишет возврат в историю."""
    user = db.get(
        User,
        participant.user_id,
        with_for_update=True,
        populate_existing=True,
    )
    if user is not None:
        user.balance_micro += participant.stake_micro
        db.add(
            LedgerEntry(
                user_id=user.id,
                kind="arena_refund",
                amount_micro=participant.stake_micro,
                balance_after_micro=user.balance_micro,
                title=f"Возврат ставки: {reason}",
                reference=f"arena:{arena.id}:refund:{participant.id}",
                created_at=now,
            )
        )


def _reset_lone_player_round_locked(
    db: Session,
    arena: Arena,
    participant: ArenaParticipant,
    now: datetime,
    settings: Settings,
) -> None:
    """
    В раунде остался один игрок — возвращаем ставку и продолжаем ту же арену:
    следующий раунд начнётся по общему расписанию.
    """
    _refund_participant_locked(
        db,
        arena,
        participant,
        now,
        reason=f"арена «{arena.title}» не набрала игроков",
    )
    db.delete(participant)
    arena.prize_pool_micro = 0
    arena.starts_at = round_deadline(now, settings.arena_round_seconds)
    arena.draw_ticket = None
    arena.winner_id = None
    arena.winner_stake_micro = None


def ensure_single_round_arena(db: Session, settings: Settings) -> None:
    """
    Гарантирует ровно одну открытую общую арену на 30 мест и 30-секундные раунды.
    Вызывается при старте сервера и безопасно переносит старые базы:
    - несколько открытых арен объединяются в одну (лишние закрываются с возвратом ставок);
    - общая арена получает 30 мест и ближайшую границу раунда.
    """
    with WRITE_LOCK:
        now = utcnow()
        migrated = db.get(AppSetting, SINGLE_ARENA_KEY) is None
        waiting = list(
            db.scalars(
                _arena_select().where(Arena.status == "waiting").order_by(Arena.id.asc())
            )
            .unique()
            .all()
        )

        if not waiting:
            keeper = _new_round_arena(db, settings, now)
        else:
            # Сохраняем арену, в которой уже есть игроки, иначе самую первую.
            keeper = next((arena for arena in waiting if len(arena.participants) > 0), waiting[0])
            for other in waiting:
                if other.id == keeper.id:
                    continue
                for participant in list(other.participants):
                    _refund_participant_locked(
                        db,
                        other,
                        participant,
                        now,
                        reason="арена закрыта при переходе на общую арену",
                    )
                    db.delete(participant)
                other.status = "cancelled"
                other.prize_pool_micro = 0
                other.starts_at = None
                other.winner_id = None
                other.winner_stake_micro = None
                other.finished_at = now

        keeper.title = ARENA_TITLE
        keeper.min_stake_micro = settings.min_arena_stake_micro
        keeper.max_players = max(2, settings.arena_slots)
        keeper.is_seed = True
        keeper.created_by_id = None
        if migrated or keeper.starts_at is None:
            keeper.starts_at = round_deadline(now, settings.arena_round_seconds)

        if migrated:
            db.add(AppSetting(key=SINGLE_ARENA_KEY, value="1"))
        try:
            db.commit()
        except IntegrityError:
            # Параллельный воркер уже выполнил миграцию — это нормально.
            db.rollback()


def _draw_locked(
    db: Session,
    arena: Arena,
    participants: list[ArenaParticipant],
    now: datetime,
) -> None:
    """Взвешенный розыгрыш банка: шанс участника равен его доле в банке."""
    total = arena.prize_pool_micro
    if total <= 0:  # pragma: no cover - защита от деления на ноль
        raise AppError("Некорректный банк арены.", "invalid_pool", 500)

    ticket = secrets.randbelow(total)
    arena.draw_ticket = ticket
    cumulative = 0
    winner_participant = participants[-1]
    for item in participants:
        cumulative += item.stake_micro
        if ticket < cumulative:
            winner_participant = item
            break

    winner_user = db.get(
        User,
        winner_participant.user_id,
        with_for_update=True,
        populate_existing=True,
    )
    if winner_user is None:  # pragma: no cover
        raise AppError("Победитель не найден.", "winner_not_found", 500)

    arena.status = "finished"
    arena.winner_id = winner_user.id
    arena.winner_stake_micro = winner_participant.stake_micro
    arena.finished_at = now

    winner_user.balance_micro += total
    db.add(
        LedgerEntry(
            user_id=winner_user.id,
            kind="arena_win",
            amount_micro=total,
            balance_after_micro=winner_user.balance_micro,
            title=f"Победа в арене «{arena.title}»",
            reference=f"arena:{arena.id}:win",
            created_at=now,
        )
    )


def _open_next_round_locked(db: Session, settings: Settings, now: datetime) -> None:
    """После розыгрыша сразу открывает следующую общую арену (если её ещё нет)."""
    db.flush()
    existing = db.scalar(select(Arena.id).where(Arena.status == "waiting").limit(1))
    if existing is not None:
        return
    _new_round_arena(db, settings, now)


def _finalize_due_locked(db: Session, settings: Settings, now: datetime) -> list[int]:
    """
    Закрывает арены с истёкшим раундом. Вызывается под WRITE_LOCK:
    - 2+ игроков: розыгрыш банка, победителю зачисляется весь банк, открывается новый раунд;
    - 1 игрок: ставка возвращается, та же арена продолжает работу со следующим раундом;
    - 0 игроков: раунд просто продлевается до следующей границы.
    """
    now = _as_utc(now)
    due_ids = list(
        db.scalars(
            select(Arena.id)
            .where(
                Arena.status == "waiting",
                Arena.starts_at.is_not(None),
                Arena.starts_at <= now,
            )
            .order_by(Arena.id.asc())
        ).all()
    )
    if not due_ids:
        return []

    finalized: list[int] = []
    for arena_id in due_ids:
        locked = db.scalar(
            select(Arena)
            .where(Arena.id == arena_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked is None or locked.status != "waiting":
            continue
        if locked.starts_at is None or _as_utc(locked.starts_at) > now:
            continue

        arena = get_arena(db, arena_id, fresh=True)
        if arena is None:  # pragma: no cover - защита от удаления между запросами
            continue
        participants = list(arena.participants)
        if len(participants) >= 2:
            _draw_locked(db, arena, participants, now)
            _open_next_round_locked(db, settings, now)
            finalized.append(arena.id)
        elif len(participants) == 1:
            _reset_lone_player_round_locked(db, arena, participants[0], now, settings)
        else:
            arena.starts_at = round_deadline(now, settings.arena_round_seconds)
        # Фиксируем изменения арены до следующей итерации (autoflush отключён).
        db.flush()

    db.commit()
    return finalized


def finalize_due_arenas(
    db: Session,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> list[int]:
    """Публичная обёртка: закрывает все арены, у которых истёк раунд."""
    with WRITE_LOCK:
        return _finalize_due_locked(db, settings, now or utcnow())


def list_arenas(db: Session, settings: Settings, user: User) -> dict:
    finalize_due_arenas(db, settings)
    user_id = user.id
    db.expire_all()

    open_arenas = (
        db.scalars(
            _arena_select()
            .where(Arena.status == "waiting")
            .order_by(Arena.id.asc())
        )
        .unique()
        .all()
    )
    recent_arenas = (
        db.scalars(
            _arena_select()
            .where(Arena.status == "finished")
            .order_by(Arena.finished_at.desc(), Arena.id.desc())
            .limit(8)
        )
        .unique()
        .all()
    )

    return {
        "open": [_serialize(arena, user_id, settings) for arena in open_arenas],
        "recent": [_serialize(arena, user_id, settings) for arena in recent_arenas],
        # Свои арены сейчас не создаются: работает одна общая арена.
        "can_create": False,
        "stake_multiplier": settings.stake_multiplier,
        "server_time": isoformat(utcnow()),
    }


def get_arena_view(db: Session, settings: Settings, user: User, arena_id: int) -> dict:
    """Одна арена для экрана колеса: свежий статус, банк и баланс игрока."""
    finalize_due_arenas(db, settings)
    user_id = user.id
    db.expire_all()

    arena = get_arena(db, arena_id, fresh=True)
    if arena is None:
        raise AppError("Арена не найдена.", "arena_not_found", 404)
    if arena.status == "cancelled":
        raise AppError("Эта арена закрыта.", "arena_closed", 404)
    db_user = db.get(User, user_id)
    return {
        "arena": _serialize(arena, user_id, settings),
        "balance": format_micro(db_user.balance_micro if db_user is not None else 0),
        "server_time": isoformat(utcnow()),
    }


def create_arena(
    db: Session,
    settings: Settings,
    user: User,
    *,
    title: str | None,
    min_stake: Decimal,
    max_players: int,
    stake: Decimal,
) -> dict:
    """Создание своих арен отключено: на сервере работает одна общая арена."""
    raise AppError(
        "Сейчас работает одна общая арена — своя арена пока недоступна.",
        "arena_single_only",
        409,
    )


def join_arena(
    db: Session,
    settings: Settings,
    user: User,
    *,
    arena_id: int,
    stake: Decimal,
) -> dict:
    user_id = user.id
    with WRITE_LOCK:
        now = utcnow()
        # Сначала закрываем арены с истёкшим раундом — вдруг эта уже разыграна.
        _finalize_due_locked(db, settings, now)
        db.expire_all()

        arena = db.scalar(select(Arena).where(Arena.id == arena_id).with_for_update())
        if arena is None:
            raise AppError("Арена не найдена.", "arena_not_found", 404)
        if arena.status != "waiting":
            raise AppError("Арена уже завершена или недоступна.", "arena_closed", 409)

        db_user = db.scalar(select(User).where(User.id == user_id).with_for_update())
        if db_user is None:
            raise AppError("Пользователь не найден.", "user_not_found", 404)

        participants = list(
            db.scalars(
                select(ArenaParticipant)
                .where(ArenaParticipant.arena_id == arena_id)
                .order_by(ArenaParticipant.id.asc())
            ).all()
        )
        existing = next((p for p in participants if p.user_id == db_user.id), None)
        if existing is None and len(participants) >= arena.max_players:
            raise AppError("Арена уже заполнена.", "arena_full", 409)

        max_stake_micro = max_join_stake_micro(arena.min_stake_micro, settings)
        stake_micro = parse_usdt_micro(
            stake,
            min_micro=arena.min_stake_micro if existing is None else 10_000,
            max_micro=max_stake_micro - (existing.stake_micro if existing else 0),
            field="Ставка",
        )

        if db_user.balance_micro < stake_micro:
            raise AppError(
                "Недостаточно USDT на балансе. Пополните кошелёк, чтобы войти в арену.",
                "insufficient_funds",
                400,
            )

        now = utcnow()
        db_user.balance_micro -= stake_micro
        arena.prize_pool_micro += stake_micro
        # Раунд идёт по фиксированному расписанию: ставка не сдвигает его конец.
        if arena.starts_at is None:
            arena.starts_at = round_deadline(now, settings.arena_round_seconds)

        if existing is not None:
            existing.stake_micro += stake_micro
        else:
            db.add(ArenaParticipant(
                arena_id=arena.id,
                user_id=db_user.id,
                stake_micro=stake_micro,
                joined_at=now,
            ))
        db.add(
            LedgerEntry(
                user_id=db_user.id,
                kind="arena_add" if existing is not None else "arena_entry",
                amount_micro=-stake_micro,
                balance_after_micro=db_user.balance_micro,
                title=(f"Дополнительная ставка: «{arena.title}»" if existing is not None else f"Вход в арену «{arena.title}»"),
                reference=f"arena:{arena.id}:entry",
                created_at=now,
            )
        )
        db.commit()
        fresh = get_arena(db, arena_id, fresh=True)
        if fresh is None:  # pragma: no cover - защита от неконсистентного состояния
            raise AppError("Арена не найдена.", "arena_not_found", 404)
        db.refresh(db_user)

        return {
            "arena": _serialize(fresh, db_user.id, settings),
            "balance": format_micro(db_user.balance_micro),
        }
