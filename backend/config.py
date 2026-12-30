from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover - dotenv не обязателен в продакшене
    pass

MICRO = 1_000_000
# Единственный администратор Arena (Telegram ID).
ADMIN_TELEGRAM_ID = 8207440476


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    try:
        return int(value) if value not in (None, "") else default
    except ValueError:
        return default


def _env_decimal(name: str, default: str) -> Decimal:
    value = os.getenv(name)
    try:
        return Decimal(value) if value not in (None, "") else Decimal(default)
    except Exception:
        return Decimal(default)


def usdt_to_micro(value: str | Decimal | int) -> int:
    return int((Decimal(str(value)) * MICRO).to_integral_value())


def normalize_database_url(url: str) -> str:
    url = url.strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def ensure_sqlite_dir(url: str) -> None:
    if not url.startswith("sqlite:///"):
        return
    path = url[len("sqlite:///") :]
    if not path or path == ":memory:" or path.startswith("file:"):
        return
    # sqlite:///C:/... on Windows or sqlite:///data/arena.db on Linux
    db_path = Path(path)
    if db_path.parent and str(db_path.parent) not in ("", "."):
        db_path.parent.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///data/arena.db"
    crypto_pay_token: str = ""
    crypto_pay_api_url: str = "https://pay.crypt.bot/api"
    crypto_asset: str = "USDT"
    invoice_ttl_seconds: int = 3600
    bot_token: str = ""
    telegram_api_url: str = "https://api.telegram.org"
    # Аватарка бота: при старте с включённым SET_BOT_AVATAR бот сам установит её через setMyProfilePhoto.
    bot_avatar_path: str = "backend/assets/bot-avatar.png"
    set_bot_avatar: bool = False
    init_data_max_age_seconds: int = 86400
    frontend_origins: str = "*"
    host: str = "0.0.0.0"
    port: int = 8000
    # Комиссии и лимиты (в USDT)
    min_deposit_usdt: Decimal = Decimal("1")
    max_deposit_usdt: Decimal = Decimal("10000")
    min_arena_stake_usdt: Decimal = Decimal("1")
    max_arena_min_stake_usdt: Decimal = Decimal("1000")
    stake_multiplier: int = 10
    max_stake_usdt: Decimal = Decimal("10000")
    # Одна общая арена: до 30 участников, новый раунд каждые 30 секунд.
    arena_slots: int = 30
    arena_round_seconds: int = 30
    # Комиссия сервиса с пополнений (процент сверх суммы пополнения) и лимиты вывода.
    deposit_fee_percent: Decimal = Decimal("1")
    min_withdrawal_usdt: Decimal = Decimal("5")
    withdrawals_enabled: bool = True
    display_rub_rate: Decimal = Decimal("92")
    display_stars_rate: Decimal = Decimal("100")
    max_active_invoices: int = 20
    # Оплата подарками Telegram: @username канала/чата, числовой ID пользователя или
    # отрицательный ID чата, куда пользователи отправляют подарки с кодом в комментарии.
    # По умолчанию — аккаунт администратора; пустое значение отключает оплату подарками.
    gift_target: str = str(ADMIN_TELEGRAM_ID)
    # @username получателя подарков (для ссылки t.me и подсказки в кошельке).
    gift_target_username: str = "walmorov"
    # Сколько Stars соответствует 1 USDT при зачислении подарка на баланс.
    gift_stars_per_usdt: Decimal = Decimal("100")
    # Срок действия кода в комментарии к подарку (секунды).
    gift_code_ttl_seconds: int = 86400

    @property
    def origins(self) -> list[str]:
        raw = self.frontend_origins.strip()
        if raw == "*" or not raw:
            return ["*"]
        return [item.strip() for item in raw.split(",") if item.strip()]

    @property
    def crypto_enabled(self) -> bool:
        return bool(self.crypto_pay_token.strip())

    @property
    def gift_enabled(self) -> bool:
        return bool(self.bot_token.strip() and self.gift_target.strip())

    @property
    def gift_target_username_display(self) -> str | None:
        """Username аккаунта-получателя подарков для ссылки t.me (если известен)."""
        target = self.gift_target.strip()
        if target.startswith("@"):
            return target[1:] or None
        return self.gift_target_username.strip().lstrip("@") or None

    @classmethod
    def from_env(cls) -> "Settings":
        display_stars_rate = _env_decimal("DISPLAY_STARS_RATE", "100")
        return cls(
            database_url=normalize_database_url(
                os.getenv("DATABASE_URL", "sqlite:///data/arena.db")
            ),
            crypto_pay_token=os.getenv("CRYPTOBOT_TOKEN", "").strip(),
            crypto_pay_api_url=os.getenv(
                "CRYPTOBOT_API_URL", "https://pay.crypt.bot/api"
            ).strip(),
            crypto_asset=os.getenv("CRYPTOBOT_ASSET", "USDT").strip().upper() or "USDT",
            invoice_ttl_seconds=_env_int("INVOICE_TTL_SECONDS", 3600),
            bot_token=os.getenv("BOT_TOKEN", "").strip(),
            telegram_api_url=os.getenv("TELEGRAM_API_URL", "https://api.telegram.org").strip().rstrip("/")
            or "https://api.telegram.org",
            bot_avatar_path=os.getenv("BOT_AVATAR_PATH", "backend/assets/bot-avatar.png").strip()
            or "backend/assets/bot-avatar.png",
            set_bot_avatar=_env_bool("SET_BOT_AVATAR", True),
            init_data_max_age_seconds=_env_int("INIT_DATA_MAX_AGE_SECONDS", 86400),
            frontend_origins=os.getenv("FRONTEND_ORIGINS", "*"),
            host=os.getenv("HOST", "0.0.0.0"),
            port=_env_int("PORT", 8000),
            min_deposit_usdt=_env_decimal("MIN_DEPOSIT_USDT", "1"),
            max_deposit_usdt=_env_decimal("MAX_DEPOSIT_USDT", "10000"),
            min_arena_stake_usdt=_env_decimal("MIN_ARENA_STAKE_USDT", "1"),
            max_arena_min_stake_usdt=_env_decimal("MAX_ARENA_MIN_STAKE_USDT", "1000"),
            stake_multiplier=_env_int("STAKE_MULTIPLIER", 10),
            max_stake_usdt=_env_decimal("MAX_STAKE_USDT", "10000"),
            arena_slots=max(2, min(30, _env_int("ARENA_SLOTS", 30))),
            arena_round_seconds=max(5, _env_int("ARENA_ROUND_SECONDS", 30)),
            deposit_fee_percent=min(
                Decimal("10"), max(Decimal("0"), _env_decimal("DEPOSIT_FEE_PERCENT", "1"))
            ),
            min_withdrawal_usdt=max(
                Decimal("1"), _env_decimal("MIN_WITHDRAWAL_USDT", "5")
            ),
            withdrawals_enabled=_env_bool("WITHDRAWALS_ENABLED", True),
            display_rub_rate=_env_decimal("DISPLAY_RUB_RATE", "92"),
            display_stars_rate=display_stars_rate,
            max_active_invoices=_env_int("MAX_ACTIVE_INVOICES", 20),
            gift_target=os.getenv("GIFT_TARGET", str(ADMIN_TELEGRAM_ID)).strip(),
            gift_target_username=(
                os.getenv("GIFT_TARGET_USERNAME", "walmorov").strip().lstrip("@")
                or "walmorov"
            ),
            gift_stars_per_usdt=max(
                Decimal("1"),
                _env_decimal("GIFT_STARS_PER_USDT", str(display_stars_rate)),
            ),
            gift_code_ttl_seconds=max(300, _env_int("GIFT_CODE_TTL_SECONDS", 86400)),
        )

    # Удобные micro-значения
    @property
    def min_deposit_micro(self) -> int:
        return usdt_to_micro(self.min_deposit_usdt)

    @property
    def max_deposit_micro(self) -> int:
        return usdt_to_micro(self.max_deposit_usdt)

    @property
    def min_arena_stake_micro(self) -> int:
        return usdt_to_micro(self.min_arena_stake_usdt)

    @property
    def max_arena_min_stake_micro(self) -> int:
        return usdt_to_micro(self.max_arena_min_stake_usdt)

    @property
    def max_stake_micro(self) -> int:
        return usdt_to_micro(self.max_stake_usdt)

    @property
    def min_withdrawal_micro(self) -> int:
        return usdt_to_micro(self.min_withdrawal_usdt)
