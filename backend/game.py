from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from .config import MICRO, Settings
from .db import isoformat, utcnow
from .errors import AppError
from .locks import WRITE_LOCK
from .models import AppSetting, Arena, ArenaParticipant, LedgerEntry, User
from .money import format_micro, parse_usdt_micro
from .serializers import full_name, serialize_arena

SEED_KEY = "initial_arenas_v1"

INITIAL_ARENAS: tuple[tuple[str, int, int], ...] = (
    # (название, минимальная ставка в USDT, максимум игроков)
    ("Стартовая арена", 1, 2),
    ("Средняя арена", 3, 3),
    ("Крупная арена", 10, 4),
)


def max_join_stake_micro(min_stake_micro: int, settings: Settings) -> int:
    return min(min_stake_micro * settings.stake_multiplier, settings.max_stake_micro)


def _as_utc(value: datetime) -> datetime:
    """SQLite возвращает даты без часового пояса — считаем их UTC (так они и сохраняются)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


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


def seed_initial_arenas(db: Session, settings: Settings) -> None:
    """Создаёт первые три арены один раз при инициализации базы."""
    with WRITE_LOCK:
        if db.get(AppSetting, SEED_KEY) is not None:
            return

        existing = db.scalar(select(func.count()).select_from(Arena)) or 0
        if existing == 0:
            for title, min_usdt, max_players in INITIAL_ARENAS:
                db.add(
                    Arena(
                        title=title,
                        min_stake_micro=min_usdt * MICRO,
                        max_players=min(max_players, settings.max_players),
                        prize_pool_micro=0,
                        status="waiting",
                        is_seed=True,
                    )
                )
        db.add(AppSetting(key=SEED_KEY, value="1"))
        try:
            db.commit()
        except IntegrityError:
            # Параллельный воркер уже засеял арены — это нормально.
            db.rollback()


def schedule_legacy_arenas(db: Session, settings: Settings) -> None:
    """
    Арены, в которых ставки были сделаны до появления колеса (starts_at = NULL),
    получают обратный отсчёт: иначе они ждали бы вечно. Новые арены всегда
    создаются с уже заданным starts_at, а возврат одинокой ставки обнуляет банк.
    """
    now = utcnow()
    with WRITE_LOCK:
        db.execute(
            update(Arena)
            .where(
                Arena.status == "waiting",
                Arena.starts_at.is_(None),
                Arena.prize_pool_micro > 0,
            )
            .values(starts_at=now + timedelta(seconds=settings.arena_countdown_seconds))
        )
        db.commit()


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


def _refund_locked(
    db: Session,
    arena: Arena,
    participant: ArenaParticipant,
    now: datetime,
) -> None:
    """В раунде остался один игрок — возвращаем ставку и открываем арену заново."""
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
                title=f"Возврат ставки: арена «{arena.title}» не набрала игроков",
                reference=f"arena:{arena.id}:refund:{participant.id}",
                created_at=now,
            )
        )
    db.delete(participant)
    arena.prize_pool_micro = 0
    arena.starts_at = None
    arena.draw_ticket = None
    arena.winner_id = None
    arena.winner_stake_micro = None


def _finalize_due_locked(db: Session, now: datetime) -> list[int]:
    """
    Закрывает арены с истёкшим обратным отсчётом. Вызывается под WRITE_LOCK:
    арена с 2+ игроками разыгрывается, арена с одним игроком возвращает ставку.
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
        # Пока ждали блокировку, другой запрос мог продлить отсчёт новой ставкой.
        if locked.starts_at is None or _as_utc(locked.starts_at) > now:
            continue

        arena = get_arena(db, arena_id, fresh=True)
        if arena is None:  # pragma: no cover - защита от удаления между запросами
            continue
        participants = list(arena.participants)
        if len(participants) >= 2:
            _draw_locked(db, arena, participants, now)
            finalized.append(arena.id)
        elif len(participants) == 1:
            _refund_locked(db, arena, participants[0], now)
        else:
            arena.starts_at = None
        # Фиксируем изменения арены до следующей итерации (autoflush отключён).
        db.flush()

    db.commit()
    return finalized


def finalize_due_arenas(db: Session, *, now: datetime | None = None) -> list[int]:
    """Публичная обёртка: закрывает все арены, у которых истёк обратный отсчёт."""
    with WRITE_LOCK:
        return _finalize_due_locked(db, now or utcnow())


def list_arenas(db: Session, settings: Settings, user: User) -> dict:
    finalize_due_arenas(db)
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
        "can_create": len(open_arenas) == 0,
        "stake_multiplier": settings.stake_multiplier,
        "server_time": isoformat(utcnow()),
    }


def get_arena_view(db: Session, settings: Settings, user: User, arena_id: int) -> dict:
    """Одна арена для экрана колеса: свежий статус, банк и баланс игрока."""
    finalize_due_arenas(db)
    user_id = user.id
    db.expire_all()

    arena = get_arena(db, arena_id, fresh=True)
    if arena is None:
        raise AppError("Арена не найдена.", "arena_not_found", 404)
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
    user_id = user.id
    with WRITE_LOCK:
        now = utcnow()
        _finalize_due_locked(db, now)
        db.expire_all()

        db_user = db.scalar(select(User).where(User.id == user_id).with_for_update())
        if db_user is None:
            raise AppError("Пользователь не найден.", "user_not_found", 404)

        open_count = (
            db.scalar(select(func.count()).select_from(Arena).where(Arena.status == "waiting"))
            or 0
        )
        if open_count > 0:
            raise AppError(
                "Создать свою арену можно, когда все открытые арены заполнены. "
                "Присоединитесь к существующей арене или дождитесь её заполнения.",
                "arenas_not_full",
                409,
            )

        if max_players < 2 or max_players > settings.max_players:
            raise AppError(
                f"Количество игроков должно быть от 2 до {settings.max_players}.",
                "invalid_players",
                400,
            )

        min_micro = parse_usdt_micro(
            min_stake,
            min_micro=settings.min_arena_stake_micro,
            max_micro=settings.max_arena_min_stake_micro,
            field="Минимальная ставка",
        )
        max_stake_micro = max_join_stake_micro(min_micro, settings)
        stake_micro = parse_usdt_micro(
            stake,
            min_micro=min_micro,
            max_micro=max_stake_micro,
            field="Ваша ставка",
        )

        if db_user.balance_micro < stake_micro:
            raise AppError(
                "Недостаточно USDT на балансе. Пополните кошелёк, чтобы создать арену.",
                "insufficient_funds",
                400,
            )

        clean_title = " ".join((title or "").split()).strip()[:60]
        if not clean_title:
            clean_title = f"Арена {full_name(db_user)}"

        now = utcnow()
        arena = Arena(
            title=clean_title,
            min_stake_micro=min_micro,
            max_players=max_players,
            prize_pool_micro=stake_micro,
            status="waiting",
            is_seed=False,
            created_by_id=db_user.id,
            created_at=now,
            # Создатель уже сделал первую ставку — запускаем обратный отсчёт.
            starts_at=now + timedelta(seconds=settings.arena_countdown_seconds),
        )
        db.add(arena)
        db.flush()

        db_user.balance_micro -= stake_micro
        db.add(
            ArenaParticipant(
                arena_id=arena.id,
                user_id=db_user.id,
                stake_micro=stake_micro,
                joined_at=now,
            )
        )
        db.add(
            LedgerEntry(
                user_id=db_user.id,
                kind="arena_entry",
                amount_micro=-stake_micro,
                balance_after_micro=db_user.balance_micro,
                title=f"Вход в арену «{clean_title}»",
                reference=f"arena:{arena.id}:entry",
                created_at=now,
            )
        )
        db.commit()

        arena_id = arena.id
        fresh = get_arena(db, arena_id, fresh=True)
        if fresh is None:  # pragma: no cover - защита от неконсистентного состояния
            raise AppError("Не удалось создать арену.", "arena_create_failed", 500)
        db.refresh(db_user)
        return {
            "arena": _serialize(fresh, db_user.id, settings),
            "balance": format_micro(db_user.balance_micro),
        }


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
        # Сначала закрываем арены с истёкшим отсчётом — вдруг эта уже разыграна.
        _finalize_due_locked(db, now)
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
        if any(participant.user_id == db_user.id for participant in participants):
            raise AppError("Вы уже участвуете в этой арене.", "already_joined", 409)
        if len(participants) >= arena.max_players:
            raise AppError("Арена уже заполнена.", "arena_full", 409)

        max_stake_micro = max_join_stake_micro(arena.min_stake_micro, settings)
        stake_micro = parse_usdt_micro(
            stake,
            min_micro=arena.min_stake_micro,
            max_micro=max_stake_micro,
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

        participant = ArenaParticipant(
            arena_id=arena.id,
            user_id=db_user.id,
            stake_micro=stake_micro,
            joined_at=now,
        )
        db.add(participant)
        db.add(
            LedgerEntry(
                user_id=db_user.id,
                kind="arena_entry",
                amount_micro=-stake_micro,
                balance_after_micro=db_user.balance_micro,
                title=f"Вход в арену «{arena.title}»",
                reference=f"arena:{arena.id}:entry",
                created_at=now,
            )
        )
        participants.append(participant)

        # Новая ставка перезапускает отсчёт (пока есть свободные места).
        # Как только арена заполнена, до розыгрыша остаётся несколько секунд.
        if len(participants) >= arena.max_players:
            fill_deadline = now + timedelta(seconds=settings.arena_fill_countdown_seconds)
            if arena.starts_at is None or _as_utc(arena.starts_at) > fill_deadline:
                arena.starts_at = fill_deadline
        else:
            arena.starts_at = now + timedelta(seconds=settings.arena_countdown_seconds)

        db.commit()
        fresh = get_arena(db, arena_id, fresh=True)
        if fresh is None:  # pragma: no cover - защита от неконсистентного состояния
            raise AppError("Арена не найдена.", "arena_not_found", 404)
        db.refresh(db_user)

        return {
            "arena": _serialize(fresh, db_user.id, settings),
            "balance": format_micro(db_user.balance_micro),
        }
