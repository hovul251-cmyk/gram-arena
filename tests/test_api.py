from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

import backend.game as game
from backend.app import create_app
from backend.config import Settings, normalize_database_url
from backend.crypto_pay import CryptoPayClient, CryptoPayError
from backend.db import build_engine

BOT_TOKEN = "12345:TEST_BOT_TOKEN"


class FakeCryptoPay:
    enabled = True

    def __init__(self) -> None:
        self.next_id = 1000
        self.invoices: dict[int, dict] = {}
        self.fail_create = False
        self.checks: dict[int, dict] = {}
        self.check_calls: list[dict] = []
        # Явный отказ API (ok=false): чек точно не создан, можно пробовать без привязки.
        self.fail_check_code: str | None = None
        self.fail_check_http = 0
        # Неоднозначная ошибка (таймаут): чек мог создаться, повторять нельзя.
        self.fail_check_ambiguous = False
        # Отклонять только чеки с привязкой к username (например, username не найден).
        self.fail_pinned = False

    def create_check(
        self,
        *,
        asset: str,
        amount: str,
        pin_to_username: str | None = None,
        pin_to_user_id: int | None = None,
    ) -> dict:
        self.check_calls.append(
            {
                "asset": asset,
                "amount": amount,
                "pin_to_username": pin_to_username,
                "pin_to_user_id": pin_to_user_id,
            }
        )
        if self.fail_check_ambiguous:
            raise CryptoPayError("timeout", ambiguous=True)
        if self.fail_check_code:
            message = self.fail_check_code
            if self.fail_check_http:
                message = f"Crypto Pay вернул HTTP {self.fail_check_http}: {self.fail_check_code}"
            raise CryptoPayError(
                message,
                code=self.fail_check_code,
                http_status=self.fail_check_http,
            )
        if self.fail_pinned and pin_to_username:
            raise CryptoPayError("USER_NOT_FOUND", code="USER_NOT_FOUND")
        self.next_id += 1
        check = {
            "check_id": self.next_id,
            "hash": f"check-{self.next_id}",
            "asset": asset,
            "amount": amount,
            "status": "active",
            "bot_check_url": f"https://t.me/CryptoBot?start=MC{self.next_id}",
            "pin_to_username": pin_to_username,
        }
        self.checks[self.next_id] = check
        return dict(check)

    def create_invoice(self, *, asset: str, amount: str, description: str, payload: str, expires_in: int) -> dict:
        if self.fail_create:
            raise CryptoPayError("fail")
        self.next_id += 1
        invoice = {
            "invoice_id": self.next_id,
            "hash": f"hash-{self.next_id}",
            "status": "active",
            "asset": asset,
            "amount": amount,
            "description": description,
            "payload": payload,
            "bot_invoice_url": f"https://t.me/CryptoBot?start=IV{self.next_id}",
            "mini_app_invoice_url": f"https://t.me/CryptoBot/app?startapp=invoice-IV{self.next_id}",
            "pay_url": f"https://t.me/CryptoBot?start=IV{self.next_id}",
            "web_app_invoice_url": f"https://t.me/CryptoBot?startapp=invoice-IV{self.next_id}",
        }
        self.invoices[self.next_id] = invoice
        return dict(invoice)

    def delete_invoice(self, invoice_id: int) -> bool:
        invoice = self.invoices.get(invoice_id)
        if invoice is None or invoice["status"] != "active":
            raise CryptoPayError("invoice is not active")
        invoice["status"] = "cancelled"
        return True

    def get_invoices(self, invoice_ids: list[int]) -> list[dict]:
        return [dict(self.invoices[item]) for item in invoice_ids if item in self.invoices]

    def mark(self, invoice_id: int, status: str) -> None:
        self.invoices[invoice_id]["status"] = status


class FakeTelegram:
    enabled = True

    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.fail = False
        self.user_gifts: dict[int, list[dict]] = {}
        self.chat_gifts: dict[str, list[dict]] = {}
        self.gift_calls: list[tuple] = []
        self.gift_fail = False

    def _gift_page(self, items: list[dict], offset: str, limit: int) -> dict:
        try:
            start = int(offset) if offset else 0
        except ValueError:
            start = 0
        page = items[start : start + limit]
        next_offset = str(start + limit) if start + limit < len(items) else ""
        return {"total_count": len(items), "gifts": page, **({"next_offset": next_offset} if next_offset else {})}

    def get_user_gifts(self, user_id: int, *, offset: str = "", limit: int = 100) -> dict:
        from backend.telegram_bot import TelegramError

        if self.gift_fail:
            raise TelegramError("Bad Request: method not available")
        self.gift_calls.append(("user", int(user_id), offset))
        return self._gift_page(self.user_gifts.get(int(user_id), []), offset, limit)

    def get_chat_gifts(self, chat_id, *, offset: str = "", limit: int = 100) -> dict:
        from backend.telegram_bot import TelegramError

        if self.gift_fail:
            raise TelegramError("Bad Request: chat not found")
        self.gift_calls.append(("chat", str(chat_id), offset))
        return self._gift_page(self.chat_gifts.get(str(chat_id), []), offset, limit)

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        button_text: str | None = None,
        button_url: str | None = None,
        disable_notification: bool = False,
    ) -> dict:
        from backend.telegram_bot import TelegramError

        if self.fail:
            raise TelegramError("Forbidden: bot was blocked by the user")
        self.messages.append(
            {
                "chat_id": chat_id,
                "text": text,
                "button_text": button_text,
                "button_url": button_url,
            }
        )
        return {"message_id": len(self.messages)}


@pytest.fixture()
def app(tmp_path):
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        crypto_pay_token="test-token",
        crypto_pay_api_url="https://example.invalid/api",
        bot_token=BOT_TOKEN,
        init_data_max_age_seconds=3600,
    )
    application = create_app(settings)
    application.state.crypto = FakeCryptoPay()
    application.state.telegram = FakeTelegram()
    return application


@pytest.fixture()
def client(app):
    with TestClient(app) as test_client:
        yield test_client


def make_guest(client: TestClient, name: str = "Игрок", username: str | None = None) -> tuple[str, dict]:
    response = client.post(
        "/api/auth/guest",
        json={"first_name": name, "username": username},
    )
    assert response.status_code == 200, response.text
    token = response.json()["token"]
    return token, {"Authorization": f"Bearer {token}"}


def topup(client: TestClient, headers: dict, amount: str) -> str:
    fake: FakeCryptoPay = client.app.state.crypto
    response = client.post("/api/wallet/deposit", json={"amount": amount}, headers=headers)
    assert response.status_code == 200, response.text
    invoice = response.json()["invoice"]
    fake.mark(fake.next_id, "paid")
    check = client.post(f"/api/wallet/deposit/{invoice['id']}/check", headers=headers)
    assert check.status_code == 200, check.text
    assert check.json()["invoice"]["credited"] is True
    return check.json()["balance"]


def link_telegram(client: TestClient, headers: dict, tg_user: dict) -> dict:
    """Привязывает текущий гостевой аккаунт к Telegram и возвращает новые заголовки."""
    login = client.post(
        "/api/auth/telegram",
        json={"init_data": build_init_data(tg_user)},
        headers=headers,
    )
    assert login.status_code == 200, login.text
    return {"Authorization": "Bearer " + login.json()["token"]}


def make_admin(client: TestClient) -> dict:
    login = client.post(
        "/api/auth/telegram",
        json={"init_data": build_init_data({"id": 8207440476, "first_name": "Admin", "username": "arena_admin"})},
    )
    assert login.status_code == 200, login.text
    assert login.json()["user"]["telegram_linked"] is True
    return {"Authorization": "Bearer " + login.json()["token"]}


def build_init_data(user: dict, auth_date: int | None = None) -> str:
    fields = {
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
        "query_id": "AAExampleQuery",
        "user": json.dumps(user, separators=(",", ":"), ensure_ascii=False),
    }
    data_check_string = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def test_admin_credit_requires_verified_admin_and_is_idempotent(client: TestClient) -> None:
    from uuid import uuid4

    _, guest = make_guest(client, "Admin", "administrator")
    payload = {"telegram_id": 8207440476, "amount": "2.50", "request_id": str(uuid4())}
    assert client.post('/api/admin/credit', json=payload, headers=guest).status_code == 403
    assert client.get('/api/me', headers=guest).json()['is_admin'] is False
    login = client.post('/api/auth/telegram', json={'init_data': build_init_data({'id': 8207440476, 'first_name': 'Admin'})}, headers=guest)
    assert login.status_code == 200
    admin = {'Authorization': 'Bearer ' + login.json()['token']}
    assert client.get('/api/me', headers=admin).json()['is_admin'] is True
    first = client.post('/api/admin/credit', json=payload, headers=admin)
    assert first.status_code == 200, first.text
    assert first.json() == {'balance': '2.50', 'duplicate': False}
    again = client.post('/api/admin/credit', json=payload, headers=admin)
    assert again.json() == {'balance': '2.50', 'duplicate': True}
    assert client.post('/api/admin/credit', json={**payload, 'amount': '3'}, headers=admin).status_code == 409
    me = client.get('/api/me', headers=admin).json()
    assert me['balance'] == '2.50'
    assert [t['kind'] for t in me['transactions']].count('admin_credit') == 1
    assert client.post('/api/admin/credit', json={**payload, 'request_id': str(uuid4()), 'telegram_id': 999}, headers=admin).status_code == 404


def test_postgres_url_normalization_and_engine() -> None:
    raw = (
        "postgresql://postgres.ref:p%40ss@aws-0-eu-central-1.pooler.supabase.com:5432/"
        "postgres?sslmode=require"
    )
    url = normalize_database_url(raw)
    assert url.startswith("postgresql+psycopg://")
    assert url.endswith("/postgres?sslmode=require")
    assert (
        normalize_database_url("postgres://u:p@h:5432/d") == "postgresql+psycopg://u:p@h:5432/d"
    )

    engine = build_engine(url)
    try:
        assert engine.dialect.name == "postgresql"
        assert engine.dialect.driver == "psycopg"
        assert engine.pool.size() == 5
    finally:
        engine.dispose()


def test_single_arena_and_auth(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["ok"] is True
    assert health.json()["payments_enabled"] is True
    assert health.json()["database"] == "sqlite"

    config = client.get("/api/config").json()
    assert config["asset"] == "USDT"
    assert config["withdrawals_enabled"] is True
    assert config["auto_withdrawals_enabled"] is True
    assert config["min_withdrawal"] == "5.00"
    assert config["deposit_fee_percent"] == 1.0
    assert config["min_deposit"] == "1.00"
    assert config["max_players"] == 30
    assert config["arena_round_seconds"] == 30

    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers={"Authorization": "Bearer nope"}).status_code == 401

    token, headers = make_guest(client, "Алексей", "alex")
    assert len(token) > 20

    me = client.get("/api/me", headers=headers)
    assert me.status_code == 200
    body = me.json()
    assert body["balance"] == "0.00"
    assert body["user"]["first_name"] == "Алексей"
    assert body["user"]["telegram_linked"] is False
    assert body["transactions"] == []
    assert body["withdrawals"] == []
    assert body["min_withdrawal"] == "5.00"
    assert body["deposit_fee_percent"] == 1.0

    arenas_response = client.get("/api/arenas", headers=headers)
    assert arenas_response.status_code == 200
    data = arenas_response.json()
    assert data["can_create"] is False
    assert len(data["open"]) == 1
    arena = data["open"][0]
    assert arena["title"] == "Общая арена"
    assert arena["status"] == "waiting"
    assert arena["min_stake"] == "1.00"
    assert arena["max_stake"] == "10.00"
    assert arena["max_players"] == 30
    assert arena["players_count"] == 0
    assert arena["prize_pool"] == "0.00"
    assert arena["participants"] == []
    assert arena["winner"] is None
    assert data["recent"] == []

    # Раунд идёт по общему расписанию: дедлайн — ближайшая граница, кратная 30 секундам.
    server_time = parse_iso(data["server_time"])
    starts_at = parse_iso(arena["starts_at"])
    assert starts_at.timestamp() % 30 == 0
    assert starts_at == game.round_deadline(server_time, 30)
    assert timedelta(0) < starts_at - server_time <= timedelta(seconds=30)


def test_deposit_credits_once_and_reconciles(client: TestClient, app) -> None:
    fake: FakeCryptoPay = app.state.crypto
    _, headers = make_guest(client, "Депозит")

    created = client.post("/api/wallet/deposit", json={"amount": "10"}, headers=headers)
    assert created.status_code == 200, created.text
    invoice = created.json()["invoice"]
    assert invoice["status"] == "active"
    assert invoice["asset"] == "USDT"
    # Пополнение на 10.00 USDT: комиссия сервиса 1% (0.10) добавляется к счёту Crypto Pay.
    assert invoice["amount"] == "10.00"
    assert invoice["fee"] == "0.10"
    assert invoice["pay_amount"] == "10.10"
    assert invoice["credited"] is False
    assert invoice["mini_app_invoice_url"].startswith("https://t.me/CryptoBot/")

    remote_id = fake.next_id
    # Пока счёт не оплачен — баланс не меняется.
    unchecked = client.post(f"/api/wallet/deposit/{invoice['id']}/check", headers=headers)
    assert unchecked.status_code == 200
    assert unchecked.json()["invoice"]["status"] == "active"
    assert unchecked.json()["balance"] == "0.00"

    fake.mark(remote_id, "paid")
    checked = client.post(f"/api/wallet/deposit/{invoice['id']}/check", headers=headers)
    assert checked.status_code == 200, checked.text
    assert checked.json()["invoice"]["credited"] is True
    assert checked.json()["balance"] == "10.00"

    again = client.post(f"/api/wallet/deposit/{invoice['id']}/check", headers=headers)
    assert again.json()["balance"] == "10.00"

    me = client.get("/api/me", headers=headers).json()
    assert me["balance"] == "10.00"
    assert len(me["transactions"]) == 1
    assert me["transactions"][0]["kind"] == "deposit"
    assert me["transactions"][0]["amount"] == "10.00"

    # Второй счёт оплачен, но клиент не вызвал check — баланс подтянется в /api/me.
    second = client.post("/api/wallet/deposit", json={"amount": "5.50"}, headers=headers)
    assert second.status_code == 200, second.text
    fake.mark(fake.next_id, "paid")
    me_after = client.get("/api/me", headers=headers).json()
    assert me_after["balance"] == "15.50"
    assert [item["amount"] for item in me_after["transactions"]][:2] == ["5.50", "10.00"]

    # Чужой счёт нельзя проверить.
    _, other_headers = make_guest(client, "Другой")
    foreign = client.post(f"/api/wallet/deposit/{invoice['id']}/check", headers=other_headers)
    assert foreign.status_code == 404

    # Ошибка Crypto Pay не ломает приложение.
    fake.fail_create = True
    bad = client.post("/api/wallet/deposit", json={"amount": "5"}, headers=headers)
    assert bad.status_code == 502
    assert bad.json()["error"]["code"] == "crypto_pay_error"

    # Некорректные суммы.
    assert client.post("/api/wallet/deposit", json={"amount": "0.5"}, headers=headers).status_code == 400
    assert client.post("/api/wallet/deposit", json={"amount": "1.005"}, headers=headers).status_code == 400


def test_deposit_disabled_without_token(client: TestClient, app) -> None:
    app.state.crypto = CryptoPayClient("", "https://example.invalid/api")
    _, headers = make_guest(client, "Без оплаты")
    response = client.post("/api/wallet/deposit", json={"amount": "5"}, headers=headers)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "payments_disabled"
    # Просмотр и арены при этом работают.
    assert client.get("/api/arenas", headers=headers).status_code == 200


class FakeClock:
    """Управляемые часы для проверки обратного отсчёта арен."""

    def __init__(self) -> None:
        self.now = datetime(2026, 1, 10, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def align_round_clock(app, clock) -> int:
    """Ставит единственной открытой арене дедлайн по управляемым часам теста."""
    from sqlalchemy import select

    from backend.models import Arena

    with app.state.SessionLocal() as db:
        arena = db.scalar(select(Arena).where(Arena.status == "waiting"))
        assert arena is not None
        arena.starts_at = game.round_deadline(clock.now, app.state.settings.arena_round_seconds)
        db.commit()
        return arena.id


def test_round_every_30_seconds_and_weighted_draw(
    client: TestClient, app, monkeypatch
) -> None:
    clock = FakeClock()
    monkeypatch.setattr(game, "utcnow", clock)
    tickets = iter([0, 3_500_000])
    monkeypatch.setattr(game.secrets, "randbelow", lambda total: next(tickets))

    _, h1 = make_guest(client, "Игрок А")
    _, h2 = make_guest(client, "Игрок Б")
    assert topup(client, h1, "20") == "20.00"
    assert topup(client, h2, "20") == "20.00"
    arena_id = align_round_clock(app, clock)

    board = client.get("/api/arenas", headers=h1).json()
    assert board["can_create"] is False
    assert [arena["id"] for arena in board["open"]] == [arena_id]
    arena = board["open"][0]
    assert arena["title"] == "Общая арена"
    assert arena["max_players"] == 30
    assert arena["min_stake"] == "1.00"
    assert arena["max_stake"] == "10.00"
    assert arena["participants"] == []
    assert parse_iso(arena["starts_at"]) == clock.now + timedelta(seconds=30)
    assert parse_iso(board["server_time"]) == clock.now

    # Свои арены отключены: на сервере работает одна общая.
    single_only = client.post(
        "/api/arenas",
        json={"title": "Своя", "min_stake": "1", "max_players": 2, "stake": "1"},
        headers=h1,
    )
    assert single_only.status_code == 409
    assert single_only.json()["error"]["code"] == "arena_single_only"

    # Валидация ставки и средств.
    too_low = client.post(f"/api/arenas/{arena_id}/join", json={"stake": "0.5"}, headers=h1)
    assert too_low.status_code == 400
    too_high = client.post(f"/api/arenas/{arena_id}/join", json={"stake": "10.01"}, headers=h1)
    assert too_high.status_code == 400
    _, h_empty = make_guest(client, "Без денег")
    no_money = client.post(f"/api/arenas/{arena_id}/join", json={"stake": "1"}, headers=h_empty)
    assert no_money.status_code == 400
    assert no_money.json()["error"]["code"] == "insufficient_funds"

    # Ставка не сдвигает конец раунда — он привязан к общему расписанию (:00 / :30).
    joined = client.post(f"/api/arenas/{arena_id}/join", json={"stake": "2"}, headers=h1)
    assert joined.status_code == 200, joined.text
    joined_data = joined.json()
    assert joined_data["balance"] == "18.00"
    assert joined_data["arena"]["status"] == "waiting"
    assert joined_data["arena"]["players_count"] == 1
    assert joined_data["arena"]["prize_pool"] == "2.00"
    assert parse_iso(joined_data["arena"]["starts_at"]) == clock.now + timedelta(seconds=30)

    too_much_extra = client.post(f"/api/arenas/{arena_id}/join", json={"stake": "9"}, headers=h1)
    assert too_much_extra.status_code == 400

    # Через 10 секунд раунд всё ещё идёт, дедлайн тот же.
    clock.advance(10)
    board = client.get("/api/arenas", headers=h1).json()
    assert len(board["open"]) == 1
    assert board["open"][0]["status"] == "waiting"
    assert parse_iso(board["open"][0]["starts_at"]) == clock.now + timedelta(seconds=20)
    assert board["recent"] == []

    # Второй игрок входит в тот же раунд; отсчёт не перезапускается.
    second = client.post(f"/api/arenas/{arena_id}/join", json={"stake": "1"}, headers=h2)
    assert second.status_code == 200, second.text
    second_data = second.json()
    assert second_data["balance"] == "19.00"
    arena_after = second_data["arena"]
    assert arena_after["players_count"] == 2
    assert arena_after["prize_pool"] == "3.00"
    assert {p["name"]: p["chance"] for p in arena_after["participants"]} == {
        "Игрок А": 66.67,
        "Игрок Б": 33.33,
    }
    assert parse_iso(arena_after["starts_at"]) == clock.now + timedelta(seconds=20)

    # За секунду до границы раунда розыгрыша ещё нет.
    clock.advance(19)
    detail = client.get(f"/api/arenas/{arena_id}", headers=h1)
    assert detail.status_code == 200
    assert detail.json()["arena"]["status"] == "waiting"
    assert detail.json()["balance"] == "18.00"

    # Ровно на границе (12:00:30) сервер разыгрывает банк: тикет 0 → победа Игрока А.
    clock.advance(1)
    detail = client.get(f"/api/arenas/{arena_id}", headers=h1).json()
    finished = detail["arena"]
    assert finished["status"] == "finished"
    assert finished["prize_pool"] == "3.00"
    assert finished["winner"]["name"] == "Игрок А"
    assert finished["winner"]["stake"] == "2.00"
    assert finished["winner"]["is_me"] is True
    assert finished["winner"]["index"] == 0
    assert parse_iso(finished["finished_at"]) == clock.now
    assert detail["balance"] == "21.00"

    me1 = client.get("/api/me", headers=h1).json()
    assert me1["balance"] == "21.00"
    assert me1["transactions"][0]["kind"] == "arena_win"
    assert me1["transactions"][0]["amount"] == "3.00"
    assert [t["kind"] for t in me1["transactions"]].count("arena_entry") == 1
    assert client.get("/api/me", headers=h2).json()["balance"] == "19.00"

    # Сразу открыт следующий раунд с дедлайном на следующей границе (12:01:00).
    board = client.get("/api/arenas", headers=h1).json()
    assert len(board["open"]) == 1
    next_arena = board["open"][0]
    next_arena_id = next_arena["id"]
    assert next_arena_id != arena_id
    assert next_arena["players_count"] == 0
    assert next_arena["prize_pool"] == "0.00"
    assert parse_iso(next_arena["starts_at"]) == clock.now + timedelta(seconds=30)
    assert board["recent"][0]["id"] == arena_id
    assert board["recent"][0]["winner"]["index"] == 0
    assert board["recent"][0]["finished_at"] is not None

    closed = client.post(f"/api/arenas/{arena_id}/join", json={"stake": "1"}, headers=h2)
    assert closed.status_code == 409
    assert closed.json()["error"]["code"] == "arena_closed"

    # Пустой раунд без ставок не создаёт новых арен: тот же слот продлевается
    # до следующей границы расписания (12:01:05 → 12:01:30).
    clock.advance(35)  # 12:01:05
    board = client.get("/api/arenas", headers=h1).json()
    assert [arena["id"] for arena in board["open"]] == [next_arena_id]
    assert parse_iso(board["open"][0]["starts_at"]) == clock.now + timedelta(seconds=25)
    assert len(board["recent"]) == 1

    # Второй раунд: три игрока, разные ставки.
    _, h4 = make_guest(client, "Игрок В")
    assert topup(client, h4, "3") == "3.00"
    clock.advance(5)  # 12:01:10
    assert (
        client.post(f"/api/arenas/{next_arena_id}/join", json={"stake": "4"}, headers=h2).status_code
        == 200
    )
    clock.advance(5)  # 12:01:15
    joined_h1 = client.post(f"/api/arenas/{next_arena_id}/join", json={"stake": "6"}, headers=h1)
    assert joined_h1.status_code == 200, joined_h1.text
    assert parse_iso(joined_h1.json()["arena"]["starts_at"]) == clock.now + timedelta(seconds=15)
    clock.advance(5)  # 12:01:20
    arena_end = client.post(f"/api/arenas/{next_arena_id}/join", json={"stake": "3"}, headers=h4)
    assert arena_end.status_code == 200, arena_end.text
    assert arena_end.json()["balance"] == "0.00"
    # Пока раунд не закончился, арена ещё открыта.
    assert arena_end.json()["arena"]["status"] == "waiting"
    assert parse_iso(arena_end.json()["arena"]["starts_at"]) == clock.now + timedelta(seconds=10)

    # Граница 12:01:30: тикет 3.5M при банке 13M — 4M (Б) → выигрывает Б,
    # хотя его ставка меньше ставки А.
    clock.advance(10)
    board = client.get("/api/arenas", headers=h4).json()
    result = next(arena for arena in board["recent"] if arena["id"] == next_arena_id)
    assert result["status"] == "finished"
    assert result["prize_pool"] == "13.00"
    assert result["winner"]["name"] == "Игрок Б"
    assert result["winner"]["index"] == 0
    assert result["winner"]["is_me"] is False
    assert client.get("/api/me", headers=h2).json()["balance"] == "28.00"
    assert client.get("/api/me", headers=h1).json()["balance"] == "15.00"
    assert client.get("/api/me", headers=h4).json()["balance"] == "0.00"

    # Следующий раунд открыт сразу после розыгрыша, дедлайн — 12:02:00.
    assert len(board["open"]) == 1
    assert board["open"][0]["id"] not in (arena_id, next_arena_id)
    assert parse_iso(board["open"][0]["starts_at"]) == clock.now + timedelta(seconds=30)


def test_lone_player_gets_refund_and_same_arena_continues(
    client: TestClient, app, monkeypatch
) -> None:
    clock = FakeClock()
    monkeypatch.setattr(game, "utcnow", clock)
    rand_calls: list[int] = []
    monkeypatch.setattr(
        game.secrets,
        "randbelow",
        lambda total: rand_calls.append(total) or 0,
    )

    _, h1 = make_guest(client, "Одиночка")
    assert topup(client, h1, "10") == "10.00"
    arena_id = align_round_clock(app, clock)

    joined = client.post(f"/api/arenas/{arena_id}/join", json={"stake": "3"}, headers=h1)
    assert joined.status_code == 200, joined.text
    assert joined.json()["balance"] == "7.00"
    assert parse_iso(joined.json()["arena"]["starts_at"]) == clock.now + timedelta(seconds=30)

    # До границы раунда ничего не происходит.
    clock.advance(29)
    waiting = client.get(f"/api/arenas/{arena_id}", headers=h1).json()
    assert waiting["arena"]["status"] == "waiting"
    assert waiting["arena"]["players_count"] == 1
    assert waiting["balance"] == "7.00"

    # Раунд закончился, соперника нет: ставка возвращается, арена продолжает работу
    # по общему расписанию (следующая граница — 12:01:00).
    clock.advance(2)  # 12:00:31
    reset = client.get(f"/api/arenas/{arena_id}", headers=h1).json()
    arena = reset["arena"]
    assert arena["id"] == arena_id
    assert arena["status"] == "waiting"
    assert arena["players_count"] == 0
    assert arena["participants"] == []
    assert arena["prize_pool"] == "0.00"
    assert arena["winner"] is None
    assert parse_iso(arena["starts_at"]) == datetime(2026, 1, 10, 12, 1, 0, tzinfo=timezone.utc)
    assert reset["balance"] == "10.00"
    assert rand_calls == []  # розыгрыш не проводился

    me = client.get("/api/me", headers=h1).json()
    assert me["balance"] == "10.00"
    assert [t["kind"] for t in me["transactions"]][:2] == ["arena_refund", "arena_entry"]
    assert me["transactions"][0]["amount"] == "3.00"
    assert "Возврат ставки" in me["transactions"][0]["title"]

    # После возврата можно снова сделать ставку — дедлайн раунда не сдвигается.
    again = client.post(f"/api/arenas/{arena_id}/join", json={"stake": "3"}, headers=h1)
    assert again.status_code == 200, again.text
    assert again.json()["balance"] == "7.00"
    assert again.json()["arena"]["players_count"] == 1
    assert parse_iso(again.json()["arena"]["starts_at"]) == datetime(
        2026, 1, 10, 12, 1, 0, tzinfo=timezone.utc
    )


def test_add_stake_updates_chance_and_refunds_total(client: TestClient, app, monkeypatch) -> None:
    clock = FakeClock()
    monkeypatch.setattr(game, 'utcnow', clock)
    _, h = make_guest(client, 'Игрок')
    topup(client, h, '10')
    arena_id = align_round_clock(app, clock)
    assert client.post(f'/api/arenas/{arena_id}/join', json={'stake':'2'}, headers=h).status_code == 200
    added = client.post(f'/api/arenas/{arena_id}/join', json={'stake':'0.50'}, headers=h)
    assert added.status_code == 200
    assert added.json()['arena']['players_count'] == 1
    assert added.json()['arena']['prize_pool'] == '2.50'
    assert added.json()['balance'] == '7.50'
    clock.advance(30)
    assert client.get(f'/api/arenas/{arena_id}', headers=h).json()['balance'] == '10.00'


def test_arena_holds_up_to_30_players(client: TestClient, app, monkeypatch) -> None:
    clock = FakeClock()
    monkeypatch.setattr(game, "utcnow", clock)
    arena_id = align_round_clock(app, clock)

    guests = []
    for index in range(31):
        _, headers = make_guest(client, f"Игрок {index + 1}")
        assert topup(client, headers, "2") == "2.00"
        guests.append(headers)

    joined = None
    for index, headers in enumerate(guests[:30]):
        joined = client.post(f"/api/arenas/{arena_id}/join", json={"stake": "1"}, headers=headers)
        assert joined.status_code == 200, (index, joined.text)
    assert joined is not None
    arena = joined.json()["arena"]
    assert arena["players_count"] == 30
    assert arena["max_players"] == 30
    assert arena["prize_pool"] == "30.00"
    assert len(arena["participants"]) == 30

    # 31-й участник уже не помещается в арену, его баланс не меняется.
    full = client.post(f"/api/arenas/{arena_id}/join", json={"stake": "1"}, headers=guests[30])
    assert full.status_code == 409
    assert full.json()["error"]["code"] == "arena_full"
    assert client.get("/api/me", headers=guests[30]).json()["balance"] == "2.00"

    # На границе раунда банк 30 USDT уходит одному победителю.
    clock.advance(30)
    detail = client.get(f"/api/arenas/{arena_id}", headers=guests[0]).json()
    finished = detail["arena"]
    assert finished["status"] == "finished"
    assert finished["winner"] is not None
    assert finished["winner"]["stake"] == "1.00"
    assert finished["prize_pool"] == "30.00"
    winner_index = finished["winner"]["index"]
    assert isinstance(winner_index, int)
    assert 0 <= winner_index < 30
    assert client.get("/api/me", headers=guests[winner_index]).json()["balance"] == "31.00"
    loser_headers = guests[(winner_index + 1) % 30]
    assert client.get("/api/me", headers=loser_headers).json()["balance"] == "1.00"


def test_single_arena_migration_refunds_extra_arenas(
    client: TestClient, app, monkeypatch
) -> None:
    from sqlalchemy import select

    from backend.models import AppSetting, Arena, ArenaParticipant, User

    clock = FakeClock()
    monkeypatch.setattr(game, "utcnow", clock)

    _, h1 = make_guest(client, "Первый")
    _, h2 = make_guest(client, "Второй")
    assert topup(client, h1, "10") == "10.00"
    assert topup(client, h2, "10") == "10.00"
    seed_id = align_round_clock(app, clock)
    assert client.post(f"/api/arenas/{seed_id}/join", json={"stake": "2"}, headers=h1).status_code == 200

    # Имитируем старую базу: несколько открытых арен и ещё не выполненная миграция.
    with app.state.SessionLocal() as db:
        flag = db.get(AppSetting, game.SINGLE_ARENA_KEY)
        assert flag is not None
        db.delete(flag)

        h2_user = db.scalar(select(User).where(User.first_name == "Второй"))
        assert h2_user is not None
        h2_id = h2_user.id
        h2_user.balance_micro -= 3_000_000
        extra = Arena(
            title="Крупная арена",
            min_stake_micro=10_000_000,
            max_players=4,
            prize_pool_micro=3_000_000,
            status="waiting",
            is_seed=True,
            created_at=clock.now,
            starts_at=None,
        )
        db.add(extra)
        db.flush()
        extra_id = extra.id
        db.add(
            ArenaParticipant(
                arena_id=extra.id,
                user_id=h2_id,
                stake_micro=3_000_000,
                joined_at=clock.now,
            )
        )
        empty = Arena(
            title="Средняя арена",
            min_stake_micro=3_000_000,
            max_players=3,
            prize_pool_micro=0,
            status="waiting",
            is_seed=True,
            created_at=clock.now,
            starts_at=None,
        )
        db.add(empty)
        db.flush()
        empty_id = empty.id
        db.commit()

        game.ensure_single_round_arena(db, app.state.settings)
        db.expire_all()

        waiting = list(db.scalars(select(Arena).where(Arena.status == "waiting")).all())
        assert len(waiting) == 1
        keeper = waiting[0]
        # Остаётся арена, в которой уже были игроки; остальные закрываются.
        assert keeper.id == seed_id
        assert keeper.title == "Общая арена"
        assert keeper.max_players == 30
        assert keeper.min_stake_micro == 1_000_000
        assert keeper.prize_pool_micro == 2_000_000
        assert keeper.starts_at is not None
        keeper_start = keeper.starts_at.replace(tzinfo=timezone.utc)
        assert keeper_start == datetime(2026, 1, 10, 12, 0, 30, tzinfo=timezone.utc)

        extra_after = db.get(Arena, extra_id)
        assert extra_after is not None
        assert extra_after.status == "cancelled"
        assert extra_after.prize_pool_micro == 0
        assert extra_after.finished_at is not None
        empty_after = db.get(Arena, empty_id)
        assert empty_after is not None
        assert empty_after.status == "cancelled"
        assert db.get(AppSetting, game.SINGLE_ARENA_KEY) is not None

        # Ставка из закрытой арены вернулась игроку.
        h2_after = db.get(User, h2_id)
        assert h2_after is not None
        assert h2_after.balance_micro == 10_000_000

    # Повторный запуск миграции безопасен и ничего не меняет.
    with app.state.SessionLocal() as db:
        game.ensure_single_round_arena(db, app.state.settings)
        db.expire_all()
        waiting = list(db.scalars(select(Arena).where(Arena.status == "waiting")).all())
        assert [arena.id for arena in waiting] == [seed_id]
        assert waiting[0].title == "Общая арена"
        assert waiting[0].starts_at is not None
        assert waiting[0].starts_at.replace(tzinfo=timezone.utc) == keeper_start

    board = client.get("/api/arenas", headers=h2).json()
    assert [arena["id"] for arena in board["open"]] == [seed_id]
    assert board["open"][0]["title"] == "Общая арена"
    assert board["open"][0]["max_players"] == 30
    assert [p["name"] for p in board["open"][0]["participants"]] == ["Первый"]
    assert board["open"][0]["prize_pool"] == "2.00"

    me2 = client.get("/api/me", headers=h2).json()
    assert me2["balance"] == "10.00"
    refunds = [item for item in me2["transactions"] if item["kind"] == "arena_refund"]
    assert len(refunds) == 1
    assert refunds[0]["amount"] == "3.00"
    assert "Возврат ставки" in refunds[0]["title"]


def test_ensure_column_adds_missing_column(tmp_path) -> None:
    from sqlalchemy import inspect, text

    from backend.db import ensure_column
    from backend.models import Arena

    engine = build_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    try:
        with engine.begin() as connection:
            connection.execute(
                text("CREATE TABLE arenas (id INTEGER PRIMARY KEY, title VARCHAR(80) NOT NULL)")
            )
            connection.execute(text("INSERT INTO arenas (id, title) VALUES (1, 'Старая арена')"))

        ddl_type = Arena.__table__.c.starts_at.type.compile(engine.dialect)
        ensure_column(engine, "arenas", "starts_at", ddl_type)
        ensure_column(engine, "arenas", "starts_at", ddl_type)  # повторный вызов безопасен

        columns = {column["name"] for column in inspect(engine).get_columns("arenas")}
        assert "starts_at" in columns
        with engine.connect() as connection:
            rows = connection.execute(text("SELECT id, title, starts_at FROM arenas")).all()
        assert rows == [(1, "Старая арена", None)]
    finally:
        engine.dispose()


def test_telegram_auth_links_guest_and_rotates_token(client: TestClient, app) -> None:
    old_token, old_headers = make_guest(client, "Гость")
    assert topup(client, old_headers, "7") == "7.00"

    tg_user = {
        "id": 555000111,
        "first_name": "Иван",
        "last_name": "Петров",
        "username": "ivan_p",
        "language_code": "ru",
    }
    init_data = build_init_data(tg_user)

    linked = client.post(
        "/api/auth/telegram",
        json={"init_data": init_data},
        headers=old_headers,
    )
    assert linked.status_code == 200, linked.text
    linked_data = linked.json()
    assert linked_data["token"] != old_token
    assert linked_data["user"]["first_name"] == "Иван"
    assert linked_data["user"]["last_name"] == "Петров"
    assert linked_data["user"]["username"] == "ivan_p"
    assert linked_data["user"]["telegram_linked"] is True
    assert linked_data["balance"] == "7.00"

    # Старый гостевой токен больше не действует.
    assert client.get("/api/me", headers=old_headers).status_code == 401
    new_headers = {"Authorization": f"Bearer {linked_data['token']}"}
    me = client.get("/api/me", headers=new_headers).json()
    assert me["balance"] == "7.00"
    assert me["user"]["telegram_linked"] is True

    # Повторный вход с тем же Telegram тем же пользователем не создаёт дубль.
    again = client.post("/api/auth/telegram", json={"init_data": build_init_data(tg_user)})
    assert again.status_code == 200
    assert again.json()["balance"] == "7.00"
    again_headers = {"Authorization": f"Bearer {again.json()['token']}"}
    assert client.get("/api/me", headers=again_headers).json()["balance"] == "7.00"

    # Неверная подпись.
    bad = client.post(
        "/api/auth/telegram",
        json={"init_data": build_init_data(tg_user) + "tampered"},
    )
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "invalid_init_data"

    # Просроченные данные.
    expired = client.post(
        "/api/auth/telegram",
        json={"init_data": build_init_data(tg_user, auth_date=int(time.time()) - 7200)},
    )
    assert expired.status_code == 401
    assert expired.json()["error"]["code"] == "init_data_expired"


def test_telegram_auth_disabled_without_bot_token(tmp_path) -> None:
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'disabled.db').as_posix()}",
        crypto_pay_token="test-token",
        bot_token="",
    )
    app = create_app(settings)
    app.state.crypto = FakeCryptoPay()
    with TestClient(app) as client:
        assert client.get("/api/config").json()["telegram_auth_enabled"] is False
        response = client.post(
            "/api/auth/telegram",
            json={"init_data": build_init_data({"id": 1, "first_name": "X"})},
        )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "telegram_auth_disabled"


def test_new_invoice_cancels_unpaid_and_credits_paid(client: TestClient, app) -> None:
    fake: FakeCryptoPay = app.state.crypto
    _, headers = make_guest(client, "Несколько счетов")

    # Неоплаченный старый счёт отменяется, когда пользователь выставляет новый.
    first = client.post("/api/wallet/deposit", json={"amount": "5"}, headers=headers)
    assert first.status_code == 200, first.text
    first_invoice = first.json()["invoice"]
    first_remote = fake.next_id

    second = client.post("/api/wallet/deposit", json={"amount": "7"}, headers=headers)
    assert second.status_code == 200, second.text
    second_invoice = second.json()["invoice"]
    second_remote = fake.next_id
    assert first_remote != second_remote
    assert fake.invoices[first_remote]["status"] == "cancelled"
    assert fake.invoices[second_remote]["status"] == "active"

    old_check = client.post(f"/api/wallet/deposit/{first_invoice['id']}/check", headers=headers)
    assert old_check.status_code == 200, old_check.text
    assert old_check.json()["invoice"]["status"] == "cancelled"
    assert old_check.json()["invoice"]["credited"] is False
    assert old_check.json()["balance"] == "0.00"

    # Если старый счёт успели оплатить до создания нового, он зачисляется,
    # а новый счёт остаётся активным.
    fake.mark(second_remote, "paid")
    third = client.post("/api/wallet/deposit", json={"amount": "3"}, headers=headers)
    assert third.status_code == 200, third.text
    third_invoice = third.json()["invoice"]
    third_remote = fake.next_id
    assert third.json()["balance"] == "7.00"
    assert third_invoice["status"] == "active"
    assert third_invoice["amount"] == "3.00"
    assert fake.invoices[second_remote]["status"] == "paid"

    me = client.get("/api/me", headers=headers).json()
    assert me["balance"] == "7.00"
    assert me["transactions"][0]["kind"] == "deposit"
    assert me["transactions"][0]["amount"] == "7.00"

    # Оплаченный счёт повторно не зачисляется.
    assert client.get("/api/me", headers=headers).json()["balance"] == "7.00"

    # Оплата нового счёта зачисляется ровно один раз.
    fake.mark(third_remote, "paid")
    checked = client.post(f"/api/wallet/deposit/{third_invoice['id']}/check", headers=headers)
    assert checked.status_code == 200, checked.text
    assert checked.json()["invoice"]["credited"] is True
    assert checked.json()["balance"] == "10.00"

    again = client.post(f"/api/wallet/deposit/{third_invoice['id']}/check", headers=headers)
    assert again.status_code == 200
    assert again.json()["balance"] == "10.00"

    # Просроченный счёт помечается expired и не зачисляется.
    fourth = client.post("/api/wallet/deposit", json={"amount": "2"}, headers=headers)
    assert fourth.status_code == 200, fourth.text
    fourth_invoice = fourth.json()["invoice"]
    fake.mark(fake.next_id, "expired")
    expired = client.post(f"/api/wallet/deposit/{fourth_invoice['id']}/check", headers=headers)
    assert expired.status_code == 200, expired.text
    assert expired.json()["invoice"]["status"] == "expired"
    assert expired.json()["balance"] == "10.00"

    # В истории только два реальных зачисления.
    deposits = [
        item for item in client.get("/api/me", headers=headers).json()["transactions"]
        if item["kind"] == "deposit"
    ]
    assert [item["amount"] for item in deposits] == ["3.00", "7.00"]
    assert first_invoice["id"] != fourth_invoice["id"]


def test_missing_remote_invoice_expires_after_ttl(client: TestClient, app) -> None:
    from datetime import datetime, timedelta, timezone

    from backend.models import CryptoInvoice

    fake: FakeCryptoPay = app.state.crypto
    _, headers = make_guest(client, "Пропавший счёт")

    created = client.post("/api/wallet/deposit", json={"amount": "4"}, headers=headers)
    assert created.status_code == 200, created.text
    invoice = created.json()["invoice"]
    remote_id = fake.next_id

    # Счёт пропал из Crypto Pay (например, удалён вручную), но срок ещё не вышел:
    # не зачисляем и не закрываем преждевременно.
    fake.invoices.pop(remote_id)
    checked = client.post(f"/api/wallet/deposit/{invoice['id']}/check", headers=headers)
    assert checked.status_code == 200, checked.text
    assert checked.json()["invoice"]["status"] == "active"
    assert checked.json()["balance"] == "0.00"

    # После истечения срока счёт закрывается локально, чтобы не ждать вечно.
    SessionLocal = app.state.SessionLocal
    with SessionLocal() as db:
        row = db.get(CryptoInvoice, invoice["id"])
        assert row is not None
        row.created_at = datetime.now(timezone.utc) - timedelta(seconds=4000)
        db.commit()

    expired = client.post(f"/api/wallet/deposit/{invoice['id']}/check", headers=headers)
    assert expired.status_code == 200, expired.text
    assert expired.json()["invoice"]["status"] == "expired"
    assert expired.json()["invoice"]["credited"] is False
    assert expired.json()["balance"] == "0.00"


def test_deposit_mismatch_and_remote_error(client: TestClient, app) -> None:
    fake: FakeCryptoPay = app.state.crypto
    _, headers = make_guest(client, "Проверка оплаты")

    created = client.post("/api/wallet/deposit", json={"amount": "5"}, headers=headers)
    invoice = created.json()["invoice"]
    remote_id = fake.next_id

    # Подменили сумму в Crypto Pay — зачислять нельзя.
    fake.invoices[remote_id]["amount"] = "4.5"
    fake.mark(remote_id, "paid")
    mismatch = client.post(f"/api/wallet/deposit/{invoice['id']}/check", headers=headers)
    assert mismatch.status_code == 200
    assert mismatch.json()["invoice"]["credited"] is False
    assert mismatch.json()["balance"] == "0.00"

    # Вернули сумму (с учётом комиссии 1%: 5.00 + 0.05 = 5.05) — теперь зачисляется ровно один раз.
    fake.invoices[remote_id]["amount"] = "5.05"
    ok = client.post(f"/api/wallet/deposit/{invoice['id']}/check", headers=headers)
    assert ok.status_code == 200
    assert ok.json()["balance"] == "5.00"

    # Сбой Crypto Pay при проверке нового активного счёта возвращает 502,
    # но не ломает баланс и не мешает открыть профиль.
    second = client.post("/api/wallet/deposit", json={"amount": "2"}, headers=headers)
    assert second.status_code == 200, second.text
    second_invoice = second.json()["invoice"]

    def broken(_ids):
        raise CryptoPayError("network")

    fake.get_invoices = broken  # type: ignore[method-assign]
    failed = client.post(f"/api/wallet/deposit/{second_invoice['id']}/check", headers=headers)
    assert failed.status_code == 502
    assert failed.json()["error"]["code"] == "crypto_pay_error"
    # /api/me при недоступном Crypto Pay по-прежнему отвечает.
    me = client.get("/api/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["balance"] == "5.00"


def test_deposit_fee_rounding_and_ledger(client: TestClient, app) -> None:
    from decimal import Decimal

    from backend.wallet import compute_deposit_fee_micro

    # Комиссия 1% округляется до цента (половина цента — вверх).
    assert compute_deposit_fee_micro(100_000_000, Decimal("1")) == 1_000_000
    assert compute_deposit_fee_micro(1_000_000, Decimal("1")) == 10_000
    assert compute_deposit_fee_micro(500_000, Decimal("1")) == 10_000  # 0.005 → 0.01
    assert compute_deposit_fee_micro(400_000, Decimal("1")) == 0  # 0.004 → 0.00
    assert compute_deposit_fee_micro(1_000_000, Decimal("0")) == 0

    fake: FakeCryptoPay = app.state.crypto
    _, headers = make_guest(client, "Комиссия")
    created = client.post("/api/wallet/deposit", json={"amount": "2.50"}, headers=headers)
    assert created.status_code == 200, created.text
    invoice = created.json()["invoice"]
    # 2.50 + 1% (0.03 с округлением 0.025 вверх) = 2.53 к оплате, на баланс — 2.50.
    assert invoice["amount"] == "2.50"
    assert invoice["fee"] == "0.03"
    assert invoice["pay_amount"] == "2.53"
    assert fake.invoices[fake.next_id]["amount"] == "2.53"
    fake.mark(fake.next_id, "paid")
    checked = client.post(f"/api/wallet/deposit/{invoice['id']}/check", headers=headers)
    assert checked.json()["balance"] == "2.50"
    me = client.get("/api/me", headers=headers).json()
    assert me["transactions"][0]["amount"] == "2.50"

    admin = make_admin(client)
    listing = client.get("/api/admin/withdrawals", headers=admin).json()
    assert listing["fees_collected"] == "0.03"


def test_withdrawal_auto_check_and_notification(client: TestClient, app) -> None:
    from uuid import uuid4

    fake: FakeCryptoPay = app.state.crypto
    telegram = app.state.telegram
    admin = make_admin(client)
    tg_user = {"id": 555001, "first_name": "Игрок", "username": "player_one"}
    login = client.post("/api/auth/telegram", json={"init_data": build_init_data(tg_user)})
    headers = {"Authorization": "Bearer " + login.json()["token"]}
    credit = client.post(
        "/api/admin/credit",
        json={"telegram_id": 555001, "amount": "20", "request_id": str(uuid4())},
        headers=admin,
    )
    assert credit.status_code == 200, credit.text

    # Неверный формат username — 422, сумма ниже минимума — 400.
    assert client.post(
        "/api/withdrawals",
        json={"amount": "5", "contact": "player_one", "request_id": str(uuid4())},
        headers=headers,
    ).status_code == 422
    assert client.post(
        "/api/withdrawals",
        json={"amount": "4.99", "contact": "@player_one", "request_id": str(uuid4())},
        headers=headers,
    ).status_code == 400

    request_id = str(uuid4())
    payload = {"amount": "5", "contact": "@player_one", "request_id": request_id}
    first = client.post("/api/withdrawals", json=payload, headers=headers)
    assert first.status_code == 200, first.text
    data = first.json()
    assert data["status"] == "paid"
    assert data["method"] == "check"
    assert data["check_url"] == "https://t.me/CryptoBot?start=MC1001"
    assert data["payout_error"] is None
    assert data["balance"] == "15.00"
    assert data["duplicate"] is False
    assert data["notified"] is True

    # Чек привязан к username из заявки, сумма — ровно сумма вывода.
    assert fake.check_calls == [
        {"asset": "USDT", "amount": "5.00", "pin_to_username": "player_one", "pin_to_user_id": None}
    ]
    assert len(telegram.messages) == 1
    message = telegram.messages[0]
    assert message["chat_id"] == 555001
    assert message["button_url"] == data["check_url"]
    assert "5.00 USDT" in message["text"] and "@player_one" in message["text"]

    # Повтор с тем же request_id — идемпотентно, без второго чека и сообщения.
    again = client.post("/api/withdrawals", json=payload, headers=headers)
    assert again.status_code == 200
    assert again.json()["duplicate"] is True
    assert again.json()["status"] == "paid"
    assert again.json()["balance"] == "15.00"
    assert len(fake.check_calls) == 1
    assert len(telegram.messages) == 1

    # Тот же request_id с другой суммой — конфликт.
    conflict = client.post("/api/withdrawals", json={**payload, "amount": "6"}, headers=headers)
    assert conflict.status_code == 409

    # Недостаточно средств.
    _, poor = make_guest(client, "Бедный")
    assert client.post(
        "/api/withdrawals",
        json={"amount": "5", "contact": "@player_one", "request_id": str(uuid4())},
        headers=poor,
    ).json()["error"]["code"] == "insufficient_funds"

    # /api/me отдаёт заявку со ссылкой на чек; в истории — списание.
    me = client.get("/api/me", headers=headers).json()
    assert me["balance"] == "15.00"
    assert me["withdrawals"][0]["id"] == request_id
    assert me["withdrawals"][0]["status"] == "paid"
    assert me["withdrawals"][0]["check_url"] == data["check_url"]
    assert any(t["kind"] == "withdrawal_hold" and t["amount"] == "-5.00" for t in me["transactions"])


def test_withdrawal_fallback_retry_manual_cancel_and_admin(client: TestClient, app) -> None:
    from uuid import uuid4

    fake: FakeCryptoPay = app.state.crypto
    telegram = app.state.telegram
    admin = make_admin(client)
    tg_user = {"id": 555002, "first_name": "Второй", "username": "second_user"}
    login = client.post("/api/auth/telegram", json={"init_data": build_init_data(tg_user)})
    headers = {"Authorization": "Bearer " + login.json()["token"]}
    client.post(
        "/api/admin/credit",
        json={"telegram_id": 555002, "amount": "40", "request_id": str(uuid4())},
        headers=admin,
    )

    def withdraw(amount: str = "5") -> dict:
        response = client.post(
            "/api/withdrawals",
            json={"amount": amount, "contact": "@second_user", "request_id": str(uuid4())},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return response.json()

    # 1. Явный отказ привязки к username → чек без привязки, выплата проходит.
    fake.fail_pinned = True
    pinned_fallback = withdraw()
    fake.fail_pinned = False
    assert pinned_fallback["status"] == "paid"
    assert pinned_fallback["method"] == "check"
    assert pinned_fallback["notified"] is True
    assert [c["pin_to_username"] for c in fake.check_calls[-2:]] == ["second_user", None]

    # 2. Таймаут (неоднозначная ошибка) → заявка pending, повтор не делаем.
    fake.fail_check_ambiguous = True
    calls_before = len(fake.check_calls)
    pending = withdraw()
    fake.fail_check_ambiguous = False
    assert pending["status"] == "pending"
    assert pending["check_url"] is None
    assert "Не удалось создать чек" in pending["payout_error"]
    assert len(fake.check_calls) == calls_before + 1
    assert pending["balance"] == "30.00"

    # Админ повторяет автовыплату — чек создаётся и приходит в Telegram.
    messages_before = len(telegram.messages)
    retry = client.post(f"/api/admin/withdrawals/{pending['id']}/retry", headers=admin)
    assert retry.status_code == 200, retry.text
    assert retry.json()["status"] == "paid"
    assert retry.json()["method"] == "check"
    assert len(telegram.messages) == messages_before + 1
    checks_after_retry = len(fake.check_calls)
    # Повторный retry не создаёт новый чек и не шлёт повторное уведомление.
    again = client.post(f"/api/admin/withdrawals/{pending['id']}/retry", headers=admin)
    assert again.status_code == 200
    assert len(fake.check_calls) == checks_after_retry
    assert len(telegram.messages) == messages_before + 1

    # 3. Crypto Pay явно отказывает → pending; админ отмечает выплату вручную.
    fake.fail_check_code = "SERVICE_UNAVAILABLE"
    manual = withdraw()
    fake.fail_check_code = None
    assert manual["status"] == "pending"
    assert "SERVICE_UNAVAILABLE" in manual["payout_error"]
    paid = client.post(f"/api/admin/withdrawals/{manual['id']}/paid", headers=admin)
    assert paid.status_code == 200
    assert paid.json()["status"] == "paid" and paid.json()["method"] == "manual"
    # Повторное «paid» идемпотентно, отмена выплаченной — 409.
    assert client.post(f"/api/admin/withdrawals/{manual['id']}/paid", headers=admin).json()["status"] == "paid"
    assert client.post(f"/api/admin/withdrawals/{manual['id']}/cancel", headers=admin).status_code == 409

    # 4. Отмена pending-заявки возвращает сумму ровно один раз.
    fake.fail_check_code = "SERVICE_UNAVAILABLE"
    cancelled = withdraw("10")
    fake.fail_check_code = None
    assert cancelled["balance"] == "15.00"
    refund = client.post(f"/api/admin/withdrawals/{cancelled['id']}/cancel", headers=admin)
    assert refund.status_code == 200 and refund.json()["status"] == "cancelled"
    again_cancel = client.post(f"/api/admin/withdrawals/{cancelled['id']}/cancel", headers=admin)
    assert again_cancel.status_code == 200 and again_cancel.json()["status"] == "cancelled"
    assert client.post(f"/api/admin/withdrawals/{cancelled['id']}/paid", headers=admin).status_code == 409
    me = client.get("/api/me", headers=headers).json()
    assert me["balance"] == "25.00"
    assert [t["amount"] for t in me["transactions"] if t["kind"] == "withdrawal_refund"] == ["10.00"]
    assert "Сумма: <b>5.00 USDT</b>" in telegram.messages[0]["text"]

    # Неизвестное действие и не-админ.
    assert client.post(f"/api/admin/withdrawals/{cancelled['id']}/bogus", headers=admin).status_code == 400
    assert client.get("/api/admin/withdrawals", headers=headers).status_code == 403
    assert client.post(f"/api/admin/withdrawals/{cancelled['id']}/paid", headers=headers).status_code == 403
    _, guest = make_guest(client, "Гость")
    assert client.get("/api/admin/withdrawals", headers=guest).status_code == 403

    listing = client.get("/api/admin/withdrawals", headers=admin).json()
    assert len(listing["withdrawals"]) == 4
    by_id = {item["id"]: item for item in listing["withdrawals"]}
    assert by_id[pending["id"]]["check_url"] == retry.json()["check_url"]
    assert by_id[manual["id"]]["method"] == "manual"
    assert listing["fees_collected"] == "0.00"


def test_withdrawal_telegram_delivery_failure_keeps_check(client: TestClient, app) -> None:
    from uuid import uuid4

    telegram = app.state.telegram
    admin = make_admin(client)
    tg_user = {"id": 555003, "first_name": "Тихий"}
    login = client.post("/api/auth/telegram", json={"init_data": build_init_data(tg_user)})
    headers = {"Authorization": "Bearer " + login.json()["token"]}
    client.post(
        "/api/admin/credit",
        json={"telegram_id": 555003, "amount": "5", "request_id": str(uuid4())},
        headers=admin,
    )
    telegram.fail = True
    response = client.post(
        "/api/withdrawals",
        json={"amount": "5", "contact": "@second_user", "request_id": str(uuid4())},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    data = response.json()
    # Чек создан и выплата закрыта, но сообщение не доставлено — ссылка остаётся в /api/me.
    assert data["status"] == "paid"
    assert data["notified"] is False
    assert data["check_url"].startswith("https://t.me/CryptoBot?start=")
    me = client.get("/api/me", headers=headers).json()
    assert me["withdrawals"][0]["check_url"] == data["check_url"]
    assert telegram.messages == []


def test_telegram_set_profile_photo_multipart(monkeypatch) -> None:
    import backend.telegram_bot as tb

    captured: dict = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self) -> bytes:
            return b'{"ok": true, "result": true}'

    def fake_urlopen(request, timeout=0):
        captured["url"] = request.full_url
        captured["body"] = request.data
        captured["headers"] = {k.lower(): v for k, v in request.header_items()}
        return FakeResponse()

    monkeypatch.setattr(tb.urllib.request, "urlopen", fake_urlopen)
    client_bot = tb.TelegramBotClient("123:ABC")
    assert client_bot.set_profile_photo(b"PNGDATA", "bot-avatar.png") is True
    assert captured["url"] == "https://api.telegram.org/bot123:ABC/setMyProfilePhoto"
    assert captured["headers"]["content-type"].startswith("multipart/form-data; boundary=")
    body: bytes = captured["body"]
    assert b'name="photo"' in body
    assert b'{"type": "static", "photo": "attach://avatar"}' in body
    assert b'name="avatar"; filename="bot-avatar.png"' in body
    assert b"PNGDATA" in body

    # Файл аватарки есть в репозитории и читается.
    from pathlib import Path

    avatar = Path(__file__).resolve().parent.parent / "backend" / "assets" / "bot-avatar.png"
    assert avatar.is_file() and avatar.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    # Без файла или токена аватарка не ставится (и не падает).
    assert tb.apply_bot_avatar(client_bot, str(avatar) + ".missing") is False
    assert tb.apply_bot_avatar(tb.TelegramBotClient(""), str(avatar)) is False


def test_crypto_pay_http_error_body_is_parsed(monkeypatch) -> None:
    import io
    import urllib.error

    import backend.crypto_pay as cp

    def raise_http(status: int, body: bytes):
        def fake_urlopen(request, timeout=0):
            raise urllib.error.HTTPError(
                request.full_url, status, "error", {"Content-Type": "application/json"}, io.BytesIO(body)
            )

        return fake_urlopen

    client = CryptoPayClient("token", api_url="https://pay.crypt.bot/api")

    # 403 с JSON-описанием: детали и код попадают в сообщение, ошибка явная (не ambiguous).
    monkeypatch.setattr(
        cp.urllib.request,
        "urlopen",
        raise_http(
            403,
            b'{"ok": false, "error": {"code": 403, "name": "FORBIDDEN", "description": "Checks are disabled"}}',
        ),
    )
    with pytest.raises(CryptoPayError) as info:
        client.create_check(asset="USDT", amount="5.00", pin_to_username="user")
    assert "HTTP 403" in str(info.value) and "FORBIDDEN" in str(info.value)
    assert "Checks are disabled" in str(info.value)
    assert info.value.code == "FORBIDDEN" and info.value.http_status == 403
    assert info.value.ambiguous is False

    # Строковая ошибка в error.
    monkeypatch.setattr(cp.urllib.request, "urlopen", raise_http(403, b'{"ok": false, "error": "METHOD_DISABLED"}'))
    with pytest.raises(CryptoPayError) as info:
        client.create_check(asset="USDT", amount="5.00")
    assert "METHOD_DISABLED" in str(info.value) and info.value.code == "METHOD_DISABLED"

    # HTML от Cloudflare не тащим в сообщение.
    monkeypatch.setattr(cp.urllib.request, "urlopen", raise_http(403, b"<html><body>Attention Required!</body></html>"))
    with pytest.raises(CryptoPayError) as info:
        client.create_check(asset="USDT", amount="5.00")
    assert str(info.value) == "Crypto Pay вернул HTTP 403"
    assert info.value.ambiguous is False

    # 5xx — неоднозначная ошибка (чек мог создаться).
    monkeypatch.setattr(cp.urllib.request, "urlopen", raise_http(502, b"<html>Bad gateway</html>"))
    with pytest.raises(CryptoPayError) as info:
        client.create_check(asset="USDT", amount="5.00")
    assert info.value.ambiguous is True

    # ok=false в теле 200: словарь ошибки читается так же.
    class FakeResponse:
        def __init__(self, body: bytes):
            self._body = body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self) -> bytes:
            return self._body

    monkeypatch.setattr(
        cp.urllib.request,
        "urlopen",
        lambda request, timeout=0: FakeResponse(
            b'{"ok": false, "error": {"code": 400, "name": "PARAM_AMOUNT", "description": "Amount is too small"}}'
        ),
    )
    with pytest.raises(CryptoPayError) as info:
        client.create_check(asset="USDT", amount="0.01")
    assert "PARAM_AMOUNT" in str(info.value) and "Amount is too small" in str(info.value)
    assert info.value.code == "PARAM_AMOUNT" and info.value.ambiguous is False


def test_withdrawal_checks_forbidden_stays_pending_with_hint(client: TestClient, app) -> None:
    from uuid import uuid4

    fake: FakeCryptoPay = app.state.crypto
    telegram = app.state.telegram
    admin = make_admin(client)
    login = client.post(
        "/api/auth/telegram",
        json={"init_data": build_init_data({"id": 555004, "first_name": "Третий", "username": "third_user"})},
    )
    headers = {"Authorization": "Bearer " + login.json()["token"]}
    client.post(
        "/api/admin/credit",
        json={"telegram_id": 555004, "amount": "10", "request_id": str(uuid4())},
        headers=admin,
    )

    # Checks выключены в приложении Crypto Pay → HTTP 403 FORBIDDEN.
    fake.fail_check_code = "FORBIDDEN"
    fake.fail_check_http = 403
    calls_before = len(fake.check_calls)
    messages_before = len(telegram.messages)
    response = client.post(
        "/api/withdrawals",
        json={"amount": "5", "contact": "@third_user", "request_id": str(uuid4())},
        headers=headers,
    )
    fake.fail_check_code = None
    fake.fail_check_http = 0
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "pending" and data["check_url"] is None
    # Чек без привязки вслепую не запрашиваем: метод запрещён для всего приложения.
    assert len(fake.check_calls) == calls_before + 1
    assert len(telegram.messages) == messages_before
    err = data["payout_error"]
    assert err.startswith("Не удалось создать чек: Crypto Pay запретил создание чеков")
    assert "Checks" in err and "Security" in err and "HTTP 403" in err and "FORBIDDEN" in err, err
    assert len(err) <= 250
    assert data["balance"] == "5.00"

    # После включения Checks админ повторяет автовыплату — чек создаётся, уведомление уходит.
    retry = client.post(f"/api/admin/withdrawals/{data['id']}/retry", headers=admin)
    assert retry.status_code == 200, retry.text
    assert retry.json()["status"] == "paid" and retry.json()["method"] == "check"
    assert len(telegram.messages) == messages_before + 1


def test_case_catalog_and_prize_thresholds(client: TestClient) -> None:
    import backend.cases as cases

    # Каталог кейсов доступен только с сессией.
    assert client.get("/api/cases").status_code == 401

    _, headers = make_guest(client, "Кейс")
    response = client.get("/api/cases", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data["cases"]) == 1
    case = data["cases"][0]
    assert case["id"] == "valmorov" and case["title"] == "Вальморов"
    assert case["price"] == "1.00" and case["enabled"] is True

    prizes = case["prizes"]
    assert [p["index"] for p in prizes] == list(range(7))
    assert [p["payout"] for p in prizes] == [
        "0.00",
        "0.20",
        "0.40",
        "0.80",
        "1.00",
        "2.00",
        "3.00",
    ]
    chances = [p["chance"] for p in prizes]
    assert chances == [25.0, 22.0, 19.0, 15.0, 10.0, 6.0, 3.0]
    assert sum(chances) == 100.0
    # Чем крупнее выигрыш, тем меньше шанс.
    assert all(bigger > smaller for bigger, smaller in zip(chances, chances[1:]))
    assert sum(p["weight"] for p in prizes) == 10_000
    assert cases.TOTAL_WEIGHT == 10_000
    assert cases.CASE_PRICE_MICRO == 1_000_000

    # Границы взвешенного выбора: тикет попадает ровно в свой приз.
    boundaries = [
        (0, 0),
        (2_499, 0),
        (2_500, 1),
        (4_699, 1),
        (4_700, 2),
        (6_599, 2),
        (6_600, 3),
        (8_099, 3),
        (8_100, 4),
        (9_099, 4),
        (9_100, 5),
        (9_699, 5),
        (9_700, 6),
        (9_999, 6),
    ]
    for ticket, expected in boundaries:
        assert cases.pick_prize_index(ticket) == expected, ticket


def test_case_open_every_prize_payout(client: TestClient, app, monkeypatch) -> None:
    from uuid import uuid4

    import backend.cases as cases

    _, headers = make_guest(client, "Все призы")
    assert topup(client, headers, "10") == "10.00"

    rolls: list[int] = []
    balance = 10.0
    tiers = [0.0, 0.2, 0.4, 0.8, 1.0, 2.0, 3.0]
    for index, (ticket, payout) in enumerate(zip([0, 2_500, 4_700, 6_600, 8_100, 9_100, 9_700], tiers)):
        monkeypatch.setattr(cases.secrets, "randbelow", lambda total, t=ticket: rolls.append(total) or t)
        response = client.post(
            "/api/cases/valmorov/open", json={"request_id": str(uuid4())}, headers=headers
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["duplicate"] is False
        assert data["opening"]["prize_index"] == index
        assert data["opening"]["payout"] == f"{payout:.2f}"
        assert data["opening"]["price"] == "1.00"
        balance = round(balance - 1.0 + payout, 2)
        assert data["balance"] == f"{balance:.2f}"
    # Генератор получает полный диапазон весов; 10 - 7 + 7.40 = 10.40.
    assert rolls == [10_000] * 7
    assert balance == 10.4
    assert client.get("/api/me", headers=headers).json()["balance"] == "10.40"


def test_case_open_charges_once_and_is_idempotent(client: TestClient, app, monkeypatch) -> None:
    from uuid import uuid4

    import backend.cases as cases

    _, headers = make_guest(client, "Крутит")

    # Без денег открыть нельзя — баланс не уходит в минус.
    poor = client.post(
        "/api/cases/valmorov/open", json={"request_id": str(uuid4())}, headers=headers
    )
    assert poor.status_code == 400
    assert poor.json()["error"]["code"] == "insufficient_funds"
    # Неизвестный кейс, неверный request_id и запрос без сессии.
    assert client.post(
        "/api/cases/unknown/open", json={"request_id": str(uuid4())}, headers=headers
    ).status_code == 404
    assert client.post(
        "/api/cases/valmorov/open", json={"request_id": "not-a-uuid"}, headers=headers
    ).status_code == 422
    assert client.post(
        "/api/cases/valmorov/open", json={"request_id": str(uuid4())}
    ).status_code == 401

    assert topup(client, headers, "10") == "10.00"
    tickets = iter([9_700, 0])
    monkeypatch.setattr(cases.secrets, "randbelow", lambda total: next(tickets))

    # 3.00 USDT: списано 1.00, начислено 3.00 → баланс 12.00.
    win_id = str(uuid4())
    won = client.post("/api/cases/valmorov/open", json={"request_id": win_id}, headers=headers)
    assert won.status_code == 200, won.text
    won_data = won.json()
    assert won_data["duplicate"] is False
    assert won_data["balance"] == "12.00"
    assert won_data["opening"] == {
        "id": win_id,
        "case_id": "valmorov",
        "price": "1.00",
        "payout": "3.00",
        "prize_index": 6,
        "created_at": won_data["opening"]["created_at"],
    }
    assert won_data["opening"]["created_at"]

    # Повтор того же запроса (например, после обрыва сети) — тот же результат,
    # без второго списания и без нового розыгрыша.
    again = client.post("/api/cases/valmorov/open", json={"request_id": win_id}, headers=headers)
    assert again.status_code == 200, again.text
    assert again.json()["duplicate"] is True
    assert again.json()["balance"] == "12.00"
    assert again.json()["opening"] == won_data["opening"]
    me = client.get("/api/me", headers=headers).json()
    assert me["balance"] == "12.00"
    assert [t["kind"] for t in me["transactions"]][:2] == ["case_win", "case_open"]
    assert [t["amount"] for t in me["transactions"]][:2] == ["3.00", "-1.00"]
    assert "Вальморов" in me["transactions"][0]["title"]

    # Чужой request_id использовать нельзя: 409 и баланс не меняется.
    _, other = make_guest(client, "Другой")
    assert topup(client, other, "5") == "5.00"
    conflict = client.post("/api/cases/valmorov/open", json={"request_id": win_id}, headers=other)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "case_conflict"
    assert client.get("/api/me", headers=other).json()["balance"] == "5.00"

    # «Ничего»: списана только цена кейса; записи case_win нет.
    empty = client.post(
        "/api/cases/valmorov/open", json={"request_id": str(uuid4())}, headers=headers
    )
    assert empty.status_code == 200, empty.text
    assert empty.json()["duplicate"] is False
    assert empty.json()["balance"] == "11.00"
    assert empty.json()["opening"]["payout"] == "0.00"
    assert empty.json()["opening"]["prize_index"] == 0
    me = client.get("/api/me", headers=headers).json()
    assert [t["kind"] for t in me["transactions"]][:3] == ["case_open", "case_win", "case_open"]
    assert [t["amount"] for t in me["transactions"]][:3] == ["-1.00", "3.00", "-1.00"]

    # Тратим остаток до нуля (все открытия — «ничего») и проверяем отказ.
    monkeypatch.setattr(cases.secrets, "randbelow", lambda total: 0)
    last = None
    for _ in range(11):
        last = client.post(
            "/api/cases/valmorov/open", json={"request_id": str(uuid4())}, headers=headers
        )
        assert last.status_code == 200, last.text
    assert last is not None and last.json()["balance"] == "0.00"
    broke = client.post(
        "/api/cases/valmorov/open", json={"request_id": str(uuid4())}, headers=headers
    )
    assert broke.status_code == 400
    assert broke.json()["error"]["code"] == "insufficient_funds"
    assert client.get("/api/me", headers=headers).json()["balance"] == "0.00"


def test_chat_messages_post_list_and_pagination(client: TestClient) -> None:
    assert client.get("/api/chat/messages").status_code == 401
    assert client.post("/api/chat/messages", json={"text": "привет"}).status_code == 401

    _, alice = make_guest(client, "Алиса", "alice_chat")
    _, bob = make_guest(client, "Боб", "bob_chat")

    empty = client.get("/api/chat/messages", headers=alice)
    assert empty.status_code == 200, empty.text
    body = empty.json()
    assert body["messages"] == []
    assert body["max_length"] == 300
    assert body["is_admin"] is False
    assert body["server_time"]

    # Пустое сообщение и слишком длинное не принимаются.
    blank = client.post("/api/chat/messages", json={"text": "   \n  "}, headers=alice)
    assert blank.status_code == 400
    assert blank.json()["error"]["code"] == "chat_empty"
    assert client.post("/api/chat/messages", json={"text": ""}, headers=alice).status_code == 422
    assert client.post("/api/chat/messages", json={"text": "а" * 301}, headers=alice).status_code == 422

    # Ровно 300 символов — можно.
    limit = client.post("/api/chat/messages", json={"text": "x" * 300}, headers=alice)
    assert limit.status_code == 200, limit.text

    # Лишние пустые строки и пробелы по краям убираются, переносы сохраняются.
    first = client.post("/api/chat/messages", json={"text": "  Привет,\n\n\n\nчат!  "}, headers=alice)
    assert first.status_code == 200, first.text
    message = first.json()["message"]
    assert message["text"] == "Привет,\n\nчат!"
    assert message["is_me"] is True
    assert message["created_at"]
    assert message["author"] == {
        "name": "Алиса",
        "username": "alice_chat",
        "photo_url": None,
        "is_admin": False,
    }

    second = client.post("/api/chat/messages", json={"text": "Ответ"}, headers=bob)
    assert second.status_code == 200, second.text

    listing = client.get("/api/chat/messages", headers=bob).json()
    assert [item["text"] for item in listing["messages"]] == [
        "x" * 300,
        "Привет,\n\nчат!",
        "Ответ",
    ]
    assert [item["is_me"] for item in listing["messages"]] == [False, False, True]
    assert listing["messages"][1]["author"]["username"] == "alice_chat"
    assert listing["messages"][2]["author"]["name"] == "Боб"

    # Дозагрузка только сообщений после after_id.
    after = client.get(f"/api/chat/messages?after_id={message['id']}", headers=alice).json()
    assert [item["text"] for item in after["messages"]] == ["Ответ"]
    assert after["messages"][0]["is_me"] is False

    # Ограничение limit работает (последние N сообщений в хронологическом порядке).
    limited = client.get("/api/chat/messages?limit=1", headers=alice).json()
    assert [item["text"] for item in limited["messages"]] == ["Ответ"]
    assert limited["has_more"] is True

    # Более ранние сообщения для кнопки «Показать ранее» (before_id).
    older = client.get(
        f"/api/chat/messages?before_id={message['id']}&limit=1", headers=alice
    ).json()
    assert [item["text"] for item in older["messages"]] == ["x" * 300]
    assert older["has_more"] is False
    # Если более ранних сообщений больше, чем лимит, has_more честно сообщает об этом.
    earlier = client.get(
        f"/api/chat/messages?before_id={second.json()['message']['id']}&limit=1", headers=alice
    ).json()
    assert [item["text"] for item in earlier["messages"]] == ["Привет,\n\nчат!"]
    assert earlier["has_more"] is True
    assert client.get("/api/chat/messages?before_id=0", headers=alice).status_code == 422


def test_chat_rate_limit_and_admin_delete(client: TestClient) -> None:
    _, user = make_guest(client, "Спамер", "spammer")
    sent_ids: list[int] = []
    for index in range(5):
        response = client.post(
            "/api/chat/messages", json={"text": f"сообщение {index}"}, headers=user
        )
        assert response.status_code == 200, response.text
        sent_ids.append(response.json()["message"]["id"])

    blocked = client.post("/api/chat/messages", json={"text": "ещё одно"}, headers=user)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "chat_rate_limited"

    _, other = make_guest(client, "Другой")
    forbidden = client.delete(f"/api/chat/messages/{sent_ids[0]}", headers=other)
    assert forbidden.status_code == 403

    admin = make_admin(client)
    deleted = client.delete(f"/api/chat/messages/{sent_ids[0]}", headers=admin)
    assert deleted.status_code == 200 and deleted.json() == {"ok": True}
    assert client.delete("/api/chat/messages/999999", headers=admin).status_code == 404

    listing = client.get("/api/chat/messages", headers=other).json()
    remaining_ids = [item["id"] for item in listing["messages"]]
    assert sent_ids[0] not in remaining_ids
    assert all(item in remaining_ids for item in sent_ids[1:])

    admin_listing = client.get("/api/chat/messages", headers=admin).json()
    assert admin_listing["is_admin"] is True
    # После удаления прошло меньше 10 секунд — новые сообщения всё ещё ограничены.
    assert client.post("/api/chat/messages", json={"text": "снова"}, headers=user).status_code == 429
    # Другой пользователь может писать (лимит у каждого свой).
    assert client.post("/api/chat/messages", json={"text": "норм"}, headers=other).status_code == 200


def _gift(
    *,
    sender_id: int = 777001,
    text: str | None = None,
    send_date: int | None = None,
    star_count: int = 100,
    gift_id: str = "bear-1",
    gift_type: str = "regular",
    **extra,
) -> dict:
    item = {
        "type": gift_type,
        "gift": {
            "id": gift_id,
            "star_count": star_count,
            "sticker": {"emoji": "🧸", "file_unique_id": f"uniq-{gift_id}"},
        },
        "sender_user": {"id": sender_id, "is_bot": False, "first_name": "Гифтер"},
        "send_date": int(time.time()) if send_date is None else send_date,
        "text": text or "",
    }
    item.update(extra)
    return item


def _telegram_login(client: TestClient, user_id: int, name: str = "Гифтер", username: str | None = None) -> dict:
    user: dict = {"id": user_id, "first_name": name}
    if username:
        user["username"] = username
    login = client.post("/api/auth/telegram", json={"init_data": build_init_data(user)})
    assert login.status_code == 200, login.text
    return {"Authorization": "Bearer " + login.json()["token"]}


def test_gift_payment_code_and_credit_once(client: TestClient, app) -> None:
    import re

    telegram: FakeTelegram = app.state.telegram
    assert client.get("/api/wallet/gifts").status_code == 401
    assert client.post("/api/wallet/gifts/intent").status_code == 401

    # Гостю без Telegram оплата подарками недоступна.
    _, guest = make_guest(client, "Гость")
    state = client.get("/api/wallet/gifts", headers=guest).json()
    assert state["enabled"] is True and state["linked"] is False
    assert state["active_code"] is None
    no_tg = client.post("/api/wallet/gifts/intent", headers=guest)
    assert no_tg.status_code == 400 and no_tg.json()["error"]["code"] == "telegram_required"
    assert client.post("/api/wallet/gifts/check", headers=guest).json()["error"]["code"] == "telegram_required"

    headers = _telegram_login(client, 777001, "Гифтер", "gifter777")
    state = client.get("/api/wallet/gifts", headers=headers).json()
    assert state["enabled"] is True and state["linked"] is True
    assert state["target"] == "8207440476"
    assert state["stars_per_usdt"] == 100.0
    assert state["fee_percent"] == 1.0
    assert state["active_code"] is None and state["recent_credits"] == []

    # Без кода проверка не проходит.
    missing = client.post("/api/wallet/gifts/check", headers=headers)
    assert missing.status_code == 400 and missing.json()["error"]["code"] == "gift_code_missing"

    intent = client.post("/api/wallet/gifts/intent", headers=headers)
    assert intent.status_code == 200, intent.text
    data = intent.json()
    assert data["created"] is True
    code = data["active_code"]["code"]
    assert re.fullmatch(r"\d{8}", code)
    assert data["active_code"]["status"] == "active"
    assert data["active_code"]["expires_at"]
    # Повторный запрос возвращает тот же активный код.
    again = client.post("/api/wallet/gifts/intent", headers=headers).json()
    assert again["created"] is False and again["active_code"]["code"] == code

    created_at = data["active_code"]["created_at"]
    from datetime import datetime as _dt

    issued_ts = int(_dt.fromisoformat(created_at.replace("Z", "+00:00")).timestamp())

    # Подарка ещё нет.
    not_found = client.post("/api/wallet/gifts/check", headers=headers)
    assert not_found.status_code == 404 and not_found.json()["error"]["code"] == "gift_not_found"
    assert telegram.gift_calls[-1] == ("user", 8207440476, "")

    gifts = telegram.user_gifts.setdefault(8207440476, [])
    # Неподходящие подарки: чужой отправитель, без кода, старый, возвращённый, не regular,
    # а также подарок без стоимости.
    gifts.extend(
        [
            _gift(sender_id=999, text=f"код {code}", send_date=issued_ts + 1),
            _gift(sender_id=777001, text="без кода", send_date=issued_ts + 1),
            _gift(sender_id=777001, text=f"код {code}", send_date=issued_ts - 600, gift_id="old"),
            _gift(sender_id=777001, text=f"код {code}", send_date=issued_ts + 1, was_refunded=True, gift_id="refund"),
            _gift(sender_id=777001, text=f"код {code}", send_date=issued_ts + 1, gift_type="unique", gift_id="uniq"),
            _gift(sender_id=777001, text=f"код {code}", send_date=issued_ts + 1, star_count=0, gift_id="free"),
        ]
    )
    still_none = client.post("/api/wallet/gifts/check", headers=headers)
    assert still_none.status_code == 404 and still_none.json()["error"]["code"] == "gift_not_found"
    assert client.get("/api/me", headers=headers).json()["balance"] == "0.00"

    # Ошибка Telegram Bot API превращается в понятный 502, баланс не меняется.
    telegram.gift_fail = True
    failed = client.post("/api/wallet/gifts/check", headers=headers)
    telegram.gift_fail = False
    assert failed.status_code == 502 and failed.json()["error"]["code"] == "gift_check_failed"
    assert client.get("/api/me", headers=headers).json()["balance"] == "0.00"

    # Настоящий подарок: 100 ⭐ → 1.00 USDT минус комиссия 1% = 0.99 USDT на баланс.
    gifts.append(
        _gift(
            sender_id=777001,
            text=f"Спасибо! Код: {code}",
            send_date=issued_ts + 2,
            star_count=100,
            gift_id="bear-1",
        )
    )
    credited = client.post("/api/wallet/gifts/check", headers=headers)
    assert credited.status_code == 200, credited.text
    payload = credited.json()
    assert payload["credited"] is True
    assert payload["stars"] == 100
    assert payload["gross"] == "1.00" and payload["fee"] == "0.01" and payload["amount"] == "0.99"
    assert payload["balance"] == "0.99"
    assert payload["active_code"]["code"] == code
    assert len(payload["credits"]) == 1
    credit = payload["credits"][0]
    assert credit["gift_id"] == "bear-1" and credit["emoji"] == "🧸" and credit["stars"] == 100
    assert credit["credit"] == "0.99"
    assert len(payload["recent_credits"]) == 1

    me = client.get("/api/me", headers=headers).json()
    assert me["balance"] == "0.99"
    assert me["transactions"][0]["kind"] == "gift_deposit"
    assert me["transactions"][0]["amount"] == "0.99"
    assert "100" in me["transactions"][0]["title"]

    # Повторная проверка не зачисляет тот же подарок второй раз.
    duplicate = client.post("/api/wallet/gifts/check", headers=headers)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "gift_already_credited"
    assert client.get("/api/me", headers=headers).json()["balance"] == "0.99"

    # Второй подарок с тем же кодом (50 ⭐ → 0.50 − 0.01 = 0.49) зачисляется отдельно.
    gifts.append(
        _gift(
            sender_id=777001,
            text=f"Ещё подарок {code}",
            send_date=issued_ts + 3,
            star_count=50,
            gift_id="bear-2",
        )
    )
    second = client.post("/api/wallet/gifts/check", headers=headers)
    assert second.status_code == 200, second.text
    assert second.json()["amount"] == "0.49" and second.json()["gross"] == "0.50"
    assert second.json()["fee"] == "0.01"
    assert second.json()["balance"] == "1.48"
    assert len(second.json()["credits"]) == 1
    assert second.json()["credits"][0]["gift_id"] == "bear-2"

    me = client.get("/api/me", headers=headers).json()
    assert me["balance"] == "1.48"
    kinds = [item["kind"] for item in me["transactions"]]
    assert kinds.count("gift_deposit") == 2
    assert "case_open" not in kinds

    # Ещё раз — снова отказ, лишних начислений нет.
    third = client.post("/api/wallet/gifts/check", headers=headers)
    assert third.status_code == 409 and third.json()["error"]["code"] == "gift_already_credited"
    assert client.get("/api/me", headers=headers).json()["balance"] == "1.48"


def test_gift_payments_disabled_without_bot(tmp_path) -> None:
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'disabled.db').as_posix()}",
        crypto_pay_token="test-token",
        crypto_pay_api_url="https://example.invalid/api",
        bot_token="",
    )
    application = create_app(settings)
    application.state.crypto = FakeCryptoPay()
    application.state.telegram = FakeTelegram()
    with TestClient(application) as test_client:
        # Без BOT_TOKEN вход через Telegram выключен, поэтому проверяем на гостевой сессии:
        # оплата подарками всё равно должна быть явно выключена на сервере.
        _, headers = make_guest(test_client, "Без бота")
        state = test_client.get("/api/wallet/gifts", headers=headers).json()
        assert state["enabled"] is False
        intent = test_client.post("/api/wallet/gifts/intent", headers=headers)
        assert intent.status_code == 503
        assert intent.json()["error"]["code"] == "gift_payments_disabled"
        check = test_client.post("/api/wallet/gifts/check", headers=headers)
        assert check.status_code == 503
        assert check.json()["error"]["code"] == "gift_payments_disabled"


def test_gift_chat_target_uses_chat_gifts(tmp_path) -> None:
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'chat.db').as_posix()}",
        crypto_pay_token="test-token",
        crypto_pay_api_url="https://example.invalid/api",
        bot_token=BOT_TOKEN,
        gift_target="@arena_gifts",
        gift_target_username="arena_gifts",
    )
    application = create_app(settings)
    fake = FakeTelegram()
    application.state.crypto = FakeCryptoPay()
    application.state.telegram = fake
    with TestClient(application) as test_client:
        headers = _telegram_login(test_client, 777003, "В чат")
        state = test_client.get("/api/wallet/gifts", headers=headers).json()
        assert state["target"] == "@arena_gifts"
        assert state["target_username"] == "arena_gifts"
        code = test_client.post("/api/wallet/gifts/intent", headers=headers).json()["active_code"]["code"]
        fake.chat_gifts["@arena_gifts"] = [
            _gift(
                sender_id=777003,
                text=f"подарок {code}",
                send_date=int(time.time()) + 1,
                star_count=50,
                gift_id="bear-chat",
            )
        ]
        credited = test_client.post("/api/wallet/gifts/check", headers=headers)
        assert credited.status_code == 200, credited.text
        assert credited.json()["amount"] == "0.49"
        assert credited.json()["balance"] == "0.49"
        assert fake.gift_calls == [("chat", "@arena_gifts", "")]
        assert fake.user_gifts == {}
