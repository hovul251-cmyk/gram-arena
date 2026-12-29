from __future__ import annotations

import secrets
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from .config import MICRO, Settings
from .db import utcnow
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


def _serialize(arena: Arena, user: User, settings: Settings) -> dict:
    return serialize_arena(
        arena,
        user.id,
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


def list_arenas(db: Session, settings: Settings, user: User) -> dict:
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
        "open": [_serialize(arena, user, settings) for arena in open_arenas],
        "recent": [_serialize(arena, user, settings) for arena in recent_arenas],
        "can_create": len(open_arenas) == 0,
        "stake_multiplier": settings.stake_multiplier,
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
    with WRITE_LOCK:
        db_user = db.scalar(select(User).where(User.id == user.id).with_for_update())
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
        return {
            "arena": _serialize(fresh, db_user, settings),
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
    with WRITE_LOCK:
        arena = db.scalar(select(Arena).where(Arena.id == arena_id).with_for_update())
        if arena is None:
            raise AppError("Арена не найдена.", "arena_not_found", 404)
        if arena.status != "waiting":
            raise AppError("Арена уже завершена или недоступна.", "arena_closed", 409)

        db_user = db.scalar(select(User).where(User.id == user.id).with_for_update())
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

        just_finished = False
        you_won = False

        if len(participants) >= arena.max_players:
            total = arena.prize_pool_micro
            if total <= 0:  # pragma: no cover - защита от деления на ноль
                raise AppError("Некорректный банк арены.", "invalid_pool", 500)

            # Криптостойкий розыгрыш: шанс каждого = его ставка / общий банк.
            ticket = secrets.randbelow(total)
            arena.draw_ticket = ticket
            cumulative = 0
            winner_participant = participants[-1]
            for item in participants:
                cumulative += item.stake_micro
                if ticket < cumulative:
                    winner_participant = item
                    break

            winner_user = db.get(User, winner_participant.user_id, with_for_update=True)
            if winner_user is None:  # pragma: no cover
                raise AppError("Победитель не найден.", "winner_not_found", 500)
            if winner_user.id == db_user.id:
                winner_user = db_user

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
            just_finished = True
            you_won = winner_user.id == db_user.id

        db.commit()
        fresh = get_arena(db, arena_id, fresh=True)
        if fresh is None:  # pragma: no cover
            raise AppError("Арена не найдена.", "arena_not_found", 404)
        db.refresh(db_user)

        return {
            "arena": _serialize(fresh, db_user, settings),
            "balance": format_micro(db_user.balance_micro),
            "just_finished": just_finished,
            "you_won": you_won,
        }
