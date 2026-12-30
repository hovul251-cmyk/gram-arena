from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base, utcnow


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    telegram_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, index=True, nullable=True)
    first_name: Mapped[str] = mapped_column(String(64), nullable=False, default="Гость")
    last_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    photo_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    balance_micro: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Arena(Base):
    __tablename__ = "arenas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(80), nullable=False)
    min_stake_micro: Mapped[int] = mapped_column(BigInteger, nullable=False)
    max_players: Mapped[int] = mapped_column(Integer, nullable=False)
    prize_pool_micro: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="waiting", index=True)
    is_seed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    winner_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    winner_stake_micro: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    draw_ticket: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    # Когда истекает обратный отсчёт до розыгрыша; NULL — ставок ещё нет.
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    participants: Mapped[list["ArenaParticipant"]] = relationship(
        back_populates="arena",
        cascade="all, delete-orphan",
        order_by="ArenaParticipant.id",
    )
    winner: Mapped[User | None] = relationship(foreign_keys=[winner_id])


class ArenaParticipant(Base):
    __tablename__ = "arena_participants"
    __table_args__ = (UniqueConstraint("arena_id", "user_id", name="uq_arena_participant"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    arena_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("arenas.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stake_micro: Mapped[int] = mapped_column(BigInteger, nullable=False)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    arena: Mapped[Arena] = relationship(back_populates="participants")
    user: Mapped[User] = relationship()


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    amount_micro: Mapped[int] = mapped_column(BigInteger, nullable=False)
    balance_after_micro: Mapped[int] = mapped_column(BigInteger, nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class CryptoInvoice(Base):
    __tablename__ = "crypto_invoices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    asset: Mapped[str] = mapped_column(String(16), nullable=False)
    # amount_micro — сумма, которую пользователь реально платит в Crypto Pay
    # (сумма пополнения + комиссия сервиса). credit_micro — сколько зачисляется
    # на баланс, fee_micro — комиссия сервиса. Для старых счетов оба поля NULL:
    # тогда комиссии не было и зачисляется вся сумма amount_micro.
    amount_micro: Mapped[int] = mapped_column(BigInteger, nullable=False)
    credit_micro: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    fee_micro: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    crypto_invoice_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="creating", index=True)
    pay_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    bot_invoice_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    mini_app_invoice_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    web_app_invoice_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    credited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Withdrawal(Base):
    __tablename__ = "withdrawals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    amount_micro: Mapped[int] = mapped_column(BigInteger, nullable=False)
    contact: Mapped[str] = mapped_column(String(64), nullable=False)
    # pending — ждёт выплаты, paid — выплачено (чеком или вручную), cancelled — отменено с возвратом.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    # Автовыплата: чек Crypto Pay, созданный ботом для получателя.
    check_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    check_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    payout_error: Mapped[str | None] = mapped_column(String(256), nullable=True)
    # check — автоматический чек, manual — администратор отметил выплату вручную.
    method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AdminCredit(Base):
    __tablename__ = "admin_credits"

    request_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    target_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    amount_micro: Mapped[int] = mapped_column(BigInteger, nullable=False)
    balance_after_micro: Mapped[int] = mapped_column(BigInteger, nullable=False)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(String(512), nullable=False, default="")
