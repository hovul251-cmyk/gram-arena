from __future__ import annotations

import threading

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .auth import (
    create_guest_user,
    get_current_user,
    get_optional_user,
    login_telegram_user,
)
from .cases import list_cases, open_case
from .chat import delete_chat_message, list_chat_messages, post_chat_message
from .config import ADMIN_TELEGRAM_ID, Settings, ensure_sqlite_dir
from .crypto_pay import CryptoPayClient
from .db import Base, build_engine, ensure_column, make_session_factory
from .deps import get_crypto, get_db, get_settings, get_telegram
from .errors import AppError
from .game import (
    create_arena,
    ensure_single_round_arena,
    get_arena_view,
    join_arena,
    list_arenas,
)
from .gifts import build_gift_state, check_gifts, create_gift_code
from .models import AdminCredit, Arena, CryptoInvoice, LedgerEntry, User, Withdrawal
from .locks import WRITE_LOCK
from .money import format_micro, parse_usdt_micro
from .schemas import (
    AdminCreditRequest,
    WithdrawalRequest,
    CaseOpenRequest,
    ChatMessageRequest,
    CreateArenaRequest,
    DepositRequest,
    GuestAuthRequest,
    JoinArenaRequest,
    TelegramAuthRequest,
)
from .serializers import (
    balance_text,
    serialize_transaction,
    serialize_user,
)
from .telegram_bot import TelegramBotClient, apply_bot_avatar
from .wallet import check_deposit, create_deposit, reconcile_user_invoices
from .withdrawals import (
    admin_list_withdrawals,
    admin_resolve_withdrawal,
    create_withdrawal,
    recent_user_withdrawals,
)

def _require_admin(user: User) -> None:
    if user.telegram_id != ADMIN_TELEGRAM_ID:
        raise AppError("Доступ запрещён.", "forbidden", 403)


def public_config(settings: Settings) -> dict:
    return {
        "asset": settings.crypto_asset,
        "payments_enabled": settings.crypto_enabled,
        "withdrawals_enabled": settings.withdrawals_enabled,
        "auto_withdrawals_enabled": settings.withdrawals_enabled and settings.crypto_enabled,
        "min_withdrawal": f"{settings.min_withdrawal_usdt:.2f}",
        "deposit_fee_percent": float(settings.deposit_fee_percent),
        "telegram_auth_enabled": bool(settings.bot_token),
        "min_deposit": f"{settings.min_deposit_usdt:.2f}",
        "max_deposit": f"{settings.max_deposit_usdt:.2f}",
        "min_arena_stake": f"{settings.min_arena_stake_usdt:.2f}",
        "max_arena_min_stake": f"{settings.max_arena_min_stake_usdt:.2f}",
        "max_players": settings.arena_slots,
        "min_players": 2,
        "arena_round_seconds": settings.arena_round_seconds,
        "stake_multiplier": settings.stake_multiplier,
        "max_stake": f"{settings.max_stake_usdt:.2f}",
        "display_rates": {
            "RUB": float(settings.display_rub_rate),
            "STARS": float(settings.display_stars_rate),
        },
        "gift_payments_enabled": settings.gift_enabled,
        "gift_target_username": settings.gift_target_username_display,
        "gift_stars_per_usdt": float(settings.gift_stars_per_usdt),
    }


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    ensure_sqlite_dir(settings.database_url)

    engine = build_engine(settings.database_url)
    SessionLocal = make_session_factory(engine)
    Base.metadata.create_all(engine)
    # create_all не меняет уже существующие таблицы, поэтому новые колонки
    # добавляем отдельно — данные и балансы при обновлении сохраняются.
    ensure_column(
        engine,
        "arenas",
        "starts_at",
        Arena.__table__.c.starts_at.type.compile(engine.dialect),
    )
    # Миграции для комиссии с пополнений и автоматического вывода чеками.
    for column in ("credit_micro", "fee_micro"):
        ensure_column(
            engine,
            "crypto_invoices",
            column,
            CryptoInvoice.__table__.c[column].type.compile(engine.dialect),
        )
    for column in ("check_id", "check_url", "payout_error", "method", "paid_at"):
        ensure_column(
            engine,
            "withdrawals",
            column,
            Withdrawal.__table__.c[column].type.compile(engine.dialect),
        )

    with SessionLocal() as db:
        # Ровно одна общая арена на 30 мест с фиксированными раундами каждые 30 секунд.
        ensure_single_round_arena(db, settings)

    crypto = CryptoPayClient(
        settings.crypto_pay_token,
        settings.crypto_pay_api_url,
    )
    telegram = TelegramBotClient(
        settings.bot_token,
        settings.telegram_api_url,
    )

    app = FastAPI(
        title="Arena API",
        version="1.0.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.SessionLocal = SessionLocal
    app.state.crypto = crypto
    app.state.telegram = telegram

    # Аватарка бота: в фоне при старте, чтобы не задерживать запуск и не падать без сети.
    if settings.set_bot_avatar and telegram.enabled:
        threading.Thread(
            target=apply_bot_avatar,
            args=(telegram, settings.bot_avatar_path),
            name="arena-bot-avatar",
            daemon=True,
        ).start()

    origins = settings.origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(AppError)
    async def _app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.get("/api/health")
    def health(settings_: Settings = Depends(get_settings)) -> dict:
        return {
            "ok": True,
            "payments_enabled": settings_.crypto_enabled,
            "telegram_auth_enabled": bool(settings_.bot_token),
            "asset": settings_.crypto_asset,
            # Диалект БД без подробностей подключения: удобно проверять, что в проде PostgreSQL.
            "database": engine.dialect.name,
        }

    @app.get("/api/config")
    def config(settings_: Settings = Depends(get_settings)) -> dict:
        return public_config(settings_)

    @app.post("/api/auth/guest")
    def auth_guest(
        payload: GuestAuthRequest,
        db: Session = Depends(get_db),
    ) -> dict:
        user, token = create_guest_user(db, payload.model_dump())
        return {
            "token": token,
            "user": serialize_user(user),
            "balance": balance_text(user),
        }

    @app.post("/api/auth/telegram")
    def auth_telegram(
        payload: TelegramAuthRequest,
        authorization: str | None = Header(default=None),
        db: Session = Depends(get_db),
        settings_: Settings = Depends(get_settings),
    ) -> dict:
        current_user = get_optional_user(authorization, db)
        user, token = login_telegram_user(
            db,
            init_data=payload.init_data,
            bot_token=settings_.bot_token,
            max_age_seconds=settings_.init_data_max_age_seconds,
            current_user=current_user,
        )
        return {
            "token": token,
            "user": serialize_user(user),
            "balance": balance_text(user),
        }

    @app.get("/api/me")
    def me(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
        settings_: Settings = Depends(get_settings),
        crypto: CryptoPayClient = Depends(get_crypto),
    ) -> dict:
        reconcile_user_invoices(db, settings_, crypto, user)
        db.refresh(user)

        entries = db.scalars(
            select(LedgerEntry)
            .where(LedgerEntry.user_id == user.id)
            .order_by(LedgerEntry.id.desc())
            .limit(40)
        ).all()

        return {
            "user": serialize_user(user),
            "is_admin": user.telegram_id == ADMIN_TELEGRAM_ID,
            "balance": balance_text(user),
            "payments_enabled": crypto.enabled,
            "asset": settings_.crypto_asset,
            "min_withdrawal": f"{settings_.min_withdrawal_usdt:.2f}",
            "deposit_fee_percent": float(settings_.deposit_fee_percent),
            "transactions": [serialize_transaction(entry) for entry in entries],
            "withdrawals": recent_user_withdrawals(db, user.id),
        }

    @app.post("/api/admin/credit")
    def admin_credit(
        payload: AdminCreditRequest,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        _require_admin(user)
        amount = parse_usdt_micro(payload.amount, min_micro=10_000, max_micro=10_000_000_000)
        key = str(payload.request_id)
        admin_id = user.id
        with WRITE_LOCK:
            target = db.scalar(select(User).where(User.telegram_id == payload.telegram_id).with_for_update())
            if target is None:
                raise AppError("Пользователь не найден. Он должен войти через Telegram.", "user_not_found", 404)
            previous = db.get(AdminCredit, key)
            if previous is not None:
                if previous.admin_id != admin_id or previous.target_id != target.id or previous.amount_micro != amount:
                    raise AppError("Идентификатор операции уже использован.", "credit_conflict", 409)
                return {"balance": format_micro(previous.balance_after_micro), "duplicate": True}
            target.balance_micro += amount
            db.add(AdminCredit(request_id=key, admin_id=admin_id, target_id=target.id,
                               amount_micro=amount, balance_after_micro=target.balance_micro))
            db.add(LedgerEntry(user_id=target.id, kind="admin_credit", amount_micro=amount,
                               balance_after_micro=target.balance_micro,
                               title="Начисление администратором", reference=f"admin:{admin_id}:{key}"))
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                raise AppError("Операция уже обработана. Обновите баланс.", "credit_conflict", 409)
            return {"balance": format_micro(target.balance_micro), "duplicate": False}

    @app.post("/api/withdrawals")
    def request_withdrawal(
        payload: WithdrawalRequest,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
        settings_: Settings = Depends(get_settings),
        crypto: CryptoPayClient = Depends(get_crypto),
        telegram: TelegramBotClient = Depends(get_telegram),
    ) -> dict:
        return create_withdrawal(
            db,
            settings_,
            crypto,
            telegram,
            user,
            amount=payload.amount,
            contact=payload.contact,
            request_id=str(payload.request_id),
        )

    @app.get("/api/admin/withdrawals")
    def admin_withdrawals(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        _require_admin(user)
        return admin_list_withdrawals(db)

    @app.post("/api/admin/withdrawals/{withdrawal_id}/{action}")
    def admin_resolve_withdrawal_route(
        withdrawal_id: str,
        action: str,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
        settings_: Settings = Depends(get_settings),
        crypto: CryptoPayClient = Depends(get_crypto),
        telegram: TelegramBotClient = Depends(get_telegram),
    ) -> dict:
        _require_admin(user)
        return admin_resolve_withdrawal(
            db, settings_, crypto, telegram, withdrawal_id, action
        )

    @app.get("/api/arenas")
    def arenas(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
        settings_: Settings = Depends(get_settings),
    ) -> dict:
        return list_arenas(db, settings_, user)

    @app.get("/api/arenas/{arena_id}")
    def arena_detail(
        arena_id: int,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
        settings_: Settings = Depends(get_settings),
    ) -> dict:
        return get_arena_view(db, settings_, user, arena_id)

    @app.post("/api/arenas")
    def arena_create(
        payload: CreateArenaRequest,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
        settings_: Settings = Depends(get_settings),
    ) -> dict:
        return create_arena(
            db,
            settings_,
            user,
            title=payload.title,
            min_stake=payload.min_stake,
            max_players=payload.max_players,
            stake=payload.stake,
        )

    @app.post("/api/arenas/{arena_id}/join")
    def arena_join(
        arena_id: int,
        payload: JoinArenaRequest,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
        settings_: Settings = Depends(get_settings),
    ) -> dict:
        return join_arena(
            db,
            settings_,
            user,
            arena_id=arena_id,
            stake=payload.stake,
        )

    @app.get("/api/cases")
    def cases(
        user: User = Depends(get_current_user),
    ) -> dict:
        return list_cases()

    @app.post("/api/cases/{case_id}/open")
    def case_open(
        case_id: str,
        payload: CaseOpenRequest,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        return open_case(db, user, case_id=case_id, request_id=payload.request_id)

    @app.get("/api/chat/messages")
    def chat_messages(
        after_id: int | None = Query(default=None, ge=1),
        before_id: int | None = Query(default=None, ge=1),
        limit: int = Query(default=80, ge=1, le=100),
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        return list_chat_messages(
            db, user, after_id=after_id, before_id=before_id, limit=limit
        )

    @app.post("/api/chat/messages")
    def chat_send(
        payload: ChatMessageRequest,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        return post_chat_message(db, user, payload.text)

    @app.delete("/api/chat/messages/{message_id}")
    def chat_delete(
        message_id: int,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        return delete_chat_message(db, user, message_id)

    @app.get("/api/wallet/gifts")
    def wallet_gifts(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
        settings_: Settings = Depends(get_settings),
    ) -> dict:
        return build_gift_state(db, settings_, user)

    @app.post("/api/wallet/gifts/intent")
    def wallet_gifts_intent(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
        settings_: Settings = Depends(get_settings),
    ) -> dict:
        return create_gift_code(db, settings_, user)

    @app.post("/api/wallet/gifts/check")
    def wallet_gifts_check(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
        settings_: Settings = Depends(get_settings),
        telegram: TelegramBotClient = Depends(get_telegram),
    ) -> dict:
        return check_gifts(db, settings_, telegram, user)

    @app.post("/api/wallet/deposit")
    def wallet_deposit(
        payload: DepositRequest,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
        settings_: Settings = Depends(get_settings),
        crypto: CryptoPayClient = Depends(get_crypto),
    ) -> dict:
        return create_deposit(db, settings_, crypto, user, payload.amount)

    @app.post("/api/wallet/deposit/{invoice_id}/check")
    def wallet_deposit_check(
        invoice_id: str,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
        settings_: Settings = Depends(get_settings),
        crypto: CryptoPayClient = Depends(get_crypto),
    ) -> dict:
        result = check_deposit(db, settings_, crypto, user, invoice_id)
        return {
            "invoice": result["invoice"],
            "balance": result["balance"],
        }

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    runtime_settings: Settings = app.state.settings
    uvicorn.run(app, host=runtime_settings.host, port=runtime_settings.port)
