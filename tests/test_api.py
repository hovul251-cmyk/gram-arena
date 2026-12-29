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


def test_seed_three_arenas_and_auth(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["ok"] is True
    assert health.json()["payments_enabled"] is True
    assert health.json()["database"] == "sqlite"

    config = client.get("/api/config").json()
    assert config["asset"] == "USDT"
    assert config["withdrawals_enabled"] is False
    assert config["min_deposit"] == "1.00"
    assert config["max_players"] == 4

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

    arenas_response = client.get("/api/arenas", headers=headers)
    assert arenas_response.status_code == 200
    data = arenas_response.json()
    assert data["can_create"] is False
    assert [arena["title"] for arena in data["open"]] == [
        "Стартовая арена",
        "Средняя арена",
        "Крупная арена",
    ]
    assert [arena["min_stake"] for arena in data["open"]] == ["1.00", "3.00", "10.00"]
    assert [arena["max_players"] for arena in data["open"]] == [2, 3, 4]
    assert data["open"][0]["max_stake"] == "10.00"
    assert data["open"][2]["max_stake"] == "100.00"
    assert data["recent"] == []


def test_deposit_credits_once_and_reconciles(client: TestClient, app) -> None:
    fake: FakeCryptoPay = app.state.crypto
    _, headers = make_guest(client, "Депозит")

    created = client.post("/api/wallet/deposit", json={"amount": "10"}, headers=headers)
    assert created.status_code == 200, created.text
    invoice = created.json()["invoice"]
    assert invoice["status"] == "active"
    assert invoice["asset"] == "USDT"
    assert invoice["amount"] == "10.00"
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


def test_arena_round_countdown_and_weighted_draw(client: TestClient, monkeypatch) -> None:
    clock = FakeClock()
    monkeypatch.setattr(game, "utcnow", clock)
    tickets = iter([0, 3_500_000])
    monkeypatch.setattr(game.secrets, "randbelow", lambda total: next(tickets))

    _, h1 = make_guest(client, "Игрок А")
    _, h2 = make_guest(client, "Игрок Б")
    assert topup(client, h1, "20") == "20.00"
    assert topup(client, h2, "20") == "20.00"

    board = client.get("/api/arenas", headers=h1).json()
    arena1, arena2, _arena3 = [arena["id"] for arena in board["open"]]
    assert board["can_create"] is False
    assert all(arena["starts_at"] is None for arena in board["open"])
    assert parse_iso(board["server_time"]) == clock.now

    # Создавать новую арену нельзя, пока открыты стартовые.
    locked = client.post(
        "/api/arenas",
        json={"title": "Своя", "min_stake": "1", "max_players": 2, "stake": "1"},
        headers=h1,
    )
    assert locked.status_code == 409
    assert locked.json()["error"]["code"] == "arenas_not_full"

    # Валидация ставки и средств.
    too_low = client.post(f"/api/arenas/{arena1}/join", json={"stake": "0.5"}, headers=h1)
    assert too_low.status_code == 400
    too_high = client.post(f"/api/arenas/{arena1}/join", json={"stake": "10.01"}, headers=h1)
    assert too_high.status_code == 400
    _, h_empty = make_guest(client, "Без денег")
    no_money = client.post(f"/api/arenas/{arena1}/join", json={"stake": "1"}, headers=h_empty)
    assert no_money.status_code == 400
    assert no_money.json()["error"]["code"] == "insufficient_funds"

    # Первая ставка запускает обратный отсчёт 20 секунд; розыгрыша сразу нет.
    joined = client.post(f"/api/arenas/{arena1}/join", json={"stake": "2"}, headers=h1)
    assert joined.status_code == 200, joined.text
    joined_data = joined.json()
    assert joined_data["balance"] == "18.00"
    assert joined_data["arena"]["status"] == "waiting"
    assert joined_data["arena"]["players_count"] == 1
    assert joined_data["arena"]["prize_pool"] == "2.00"
    assert parse_iso(joined_data["arena"]["starts_at"]) == clock.now + timedelta(seconds=20)

    duplicate = client.post(f"/api/arenas/{arena1}/join", json={"stake": "1"}, headers=h1)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "already_joined"

    # Пока отсчёт не истёк, арена открыта.
    clock.advance(10)
    board = client.get("/api/arenas", headers=h1).json()
    assert parse_iso(board["server_time"]) == clock.now
    assert [arena["status"] for arena in board["open"]] == ["waiting", "waiting", "waiting"]
    assert board["recent"] == []

    # Вторая ставка перезапускает отсчёт и заполняет арену (2 игрока):
    # до розыгрыша остаётся 5 секунд.
    second = client.post(f"/api/arenas/{arena1}/join", json={"stake": "1"}, headers=h2)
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
    assert parse_iso(arena_after["starts_at"]) == clock.now + timedelta(seconds=5)

    # Заполненная арена не принимает новых игроков.
    _, h3 = make_guest(client, "Лишний")
    full = client.post(f"/api/arenas/{arena1}/join", json={"stake": "1"}, headers=h3)
    assert full.status_code == 409
    assert full.json()["error"]["code"] == "arena_full"

    # За секунду до конца отсчёта розыгрыша ещё нет.
    clock.advance(4)
    detail = client.get(f"/api/arenas/{arena1}", headers=h1)
    assert detail.status_code == 200
    assert detail.json()["arena"]["status"] == "waiting"
    assert detail.json()["balance"] == "18.00"

    # Отсчёт истёк: сервер разыграл банк (тикет 0 → победа Игрока А).
    clock.advance(1)
    detail = client.get(f"/api/arenas/{arena1}", headers=h1).json()
    finished = detail["arena"]
    assert finished["status"] == "finished"
    assert finished["prize_pool"] == "3.00"
    assert finished["winner"]["name"] == "Игрок А"
    assert finished["winner"]["stake"] == "2.00"
    assert finished["winner"]["is_me"] is True
    assert finished["winner"]["index"] == 0
    assert detail["balance"] == "21.00"

    me1 = client.get("/api/me", headers=h1).json()
    assert me1["balance"] == "21.00"
    assert me1["transactions"][0]["kind"] == "arena_win"
    assert me1["transactions"][0]["amount"] == "3.00"
    assert [t["kind"] for t in me1["transactions"]].count("arena_entry") == 1
    assert client.get("/api/me", headers=h2).json()["balance"] == "19.00"

    board = client.get("/api/arenas", headers=h1).json()
    assert arena1 not in [arena["id"] for arena in board["open"]]
    assert board["recent"][0]["id"] == arena1
    assert board["recent"][0]["winner"]["index"] == 0
    assert board["recent"][0]["finished_at"] is not None

    closed = client.post(f"/api/arenas/{arena1}/join", json={"stake": "1"}, headers=h2)
    assert closed.status_code == 409
    assert closed.json()["error"]["code"] == "arena_closed"

    # Средняя арена: 3 игрока. Каждая новая ставка перезапускает отсчёт,
    # после заполнения до старта остаётся 5 секунд.
    assert client.post(f"/api/arenas/{arena2}/join", json={"stake": "4"}, headers=h2).status_code == 200
    clock.advance(12)
    joined_h1 = client.post(f"/api/arenas/{arena2}/join", json={"stake": "6"}, headers=h1)
    assert joined_h1.status_code == 200, joined_h1.text
    assert parse_iso(joined_h1.json()["arena"]["starts_at"]) == clock.now + timedelta(seconds=20)

    clock.advance(12)
    _, h4 = make_guest(client, "Игрок В")
    assert topup(client, h4, "3") == "3.00"
    arena2_end = client.post(f"/api/arenas/{arena2}/join", json={"stake": "3"}, headers=h4)
    assert arena2_end.status_code == 200, arena2_end.text
    arena2_data = arena2_end.json()
    assert arena2_data["balance"] == "0.00"
    # Пока идёт отсчёт, арена ещё не завершена, хотя уже заполнена.
    assert arena2_data["arena"]["status"] == "waiting"
    assert parse_iso(arena2_data["arena"]["starts_at"]) == clock.now + timedelta(seconds=5)
    assert client.get("/api/arenas", headers=h1).json()["can_create"] is False

    clock.advance(5)
    board = client.get("/api/arenas", headers=h4).json()
    arena2_result = next(arena for arena in board["recent"] if arena["id"] == arena2)
    assert arena2_result["status"] == "finished"
    assert arena2_result["prize_pool"] == "13.00"
    # Тикет 3.5M при банке 13M: 4M (Б) + 6M (А) + 3M (В) → выигрывает Б,
    # хотя его ставка меньше ставки А.
    assert arena2_result["winner"]["name"] == "Игрок Б"
    assert arena2_result["winner"]["index"] == 0
    assert arena2_result["winner"]["is_me"] is False
    assert client.get("/api/me", headers=h2).json()["balance"] == "28.00"
    assert client.get("/api/me", headers=h1).json()["balance"] == "15.00"
    assert client.get("/api/me", headers=h4).json()["balance"] == "0.00"


def test_arena_lone_player_is_refunded_and_arena_resets(client: TestClient, monkeypatch) -> None:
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
    arena_id = client.get("/api/arenas", headers=h1).json()["open"][0]["id"]

    joined = client.post(f"/api/arenas/{arena_id}/join", json={"stake": "3"}, headers=h1)
    assert joined.status_code == 200, joined.text
    assert joined.json()["balance"] == "7.00"
    assert parse_iso(joined.json()["arena"]["starts_at"]) == clock.now + timedelta(seconds=20)

    # До конца отсчёта ничего не происходит.
    clock.advance(19)
    waiting = client.get(f"/api/arenas/{arena_id}", headers=h1).json()
    assert waiting["arena"]["status"] == "waiting"
    assert waiting["arena"]["players_count"] == 1
    assert waiting["balance"] == "7.00"

    # Отсчёт истёк, второй игрок не пришёл: ставка возвращается, арена снова открыта.
    clock.advance(2)
    reset = client.get(f"/api/arenas/{arena_id}", headers=h1).json()
    arena = reset["arena"]
    assert arena["status"] == "waiting"
    assert arena["players_count"] == 0
    assert arena["participants"] == []
    assert arena["prize_pool"] == "0.00"
    assert arena["starts_at"] is None
    assert arena["winner"] is None
    assert reset["balance"] == "10.00"
    assert rand_calls == []  # розыгрыш не проводился

    me = client.get("/api/me", headers=h1).json()
    assert me["balance"] == "10.00"
    assert [t["kind"] for t in me["transactions"]][:2] == ["arena_refund", "arena_entry"]
    assert me["transactions"][0]["amount"] == "3.00"
    assert "Возврат ставки" in me["transactions"][0]["title"]

    # После возврата можно снова сделать ставку — отсчёт запускается заново.
    again = client.post(f"/api/arenas/{arena_id}/join", json={"stake": "3"}, headers=h1)
    assert again.status_code == 200, again.text
    assert again.json()["balance"] == "7.00"
    assert again.json()["arena"]["players_count"] == 1
    assert parse_iso(again.json()["arena"]["starts_at"]) == clock.now + timedelta(seconds=20)


def test_arena_creation_after_all_rounds_finish(client: TestClient, app, monkeypatch) -> None:
    from sqlalchemy import update

    from backend.models import Arena

    clock = FakeClock()
    monkeypatch.setattr(game, "utcnow", clock)
    # Тикеты: первый розыгрыш (арена 1) — победа Игрока А; второй (своя арена) — победа Игрока Б.
    tickets = iter([0, 2_500_000])
    monkeypatch.setattr(game.secrets, "randbelow", lambda total: next(tickets))

    _, h1 = make_guest(client, "Игрок А")
    _, h2 = make_guest(client, "Игрок Б")
    assert topup(client, h1, "20") == "20.00"
    assert topup(client, h2, "20") == "20.00"

    board = client.get("/api/arenas", headers=h1).json()
    arena1, arena2, arena3 = [arena["id"] for arena in board["open"]]
    # Подготовим состояние: две стартовые арены уже завершены.
    with app.state.SessionLocal() as db:
        db.execute(
            update(Arena)
            .where(Arena.id.in_([arena2, arena3]))
            .values(status="finished", finished_at=clock.now)
        )
        db.commit()

    assert client.post(f"/api/arenas/{arena1}/join", json={"stake": "2"}, headers=h1).status_code == 200
    assert client.post(f"/api/arenas/{arena1}/join", json={"stake": "1"}, headers=h2).status_code == 200
    clock.advance(5)
    board = client.get("/api/arenas", headers=h1).json()
    assert board["open"] == []
    assert board["can_create"] is True
    assert len(board["recent"]) == 3

    # Все открытые арены заполнены (розыграны) → можно создать свою.
    created = client.post(
        "/api/arenas",
        json={"title": "Вечерняя арена", "min_stake": "1", "max_players": 2, "stake": "2"},
        headers=h1,
    )
    assert created.status_code == 200, created.text
    created_data = created.json()
    assert created_data["balance"] == "19.00"  # 20 - 2 + 3 (выигрыш) - 2 (своя ставка)
    arena = created_data["arena"]
    assert arena["title"] == "Вечерняя арена"
    assert arena["status"] == "waiting"
    assert arena["is_seed"] is False
    assert arena["created_by_me"] is True
    assert arena["players_count"] == 1
    assert arena["participants"][0]["is_me"] is True
    assert arena["prize_pool"] == "2.00"
    assert parse_iso(arena["starts_at"]) == clock.now + timedelta(seconds=20)

    board = client.get("/api/arenas", headers=h1).json()
    assert board["can_create"] is False
    assert len(board["open"]) == 1
    blocked = client.post(
        "/api/arenas",
        json={"title": "Ещё одна", "min_stake": "1", "max_players": 2, "stake": "1"},
        headers=h2,
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "arenas_not_full"

    # Второй игрок заполняет пользовательскую арену: старт через 5 секунд.
    join_created = client.post(f"/api/arenas/{arena['id']}/join", json={"stake": "1"}, headers=h2)
    assert join_created.status_code == 200, join_created.text
    assert join_created.json()["balance"] == "18.00"  # 20 - 1 (арена 1) - 1 (своя)
    assert join_created.json()["arena"]["status"] == "waiting"
    assert parse_iso(join_created.json()["arena"]["starts_at"]) == clock.now + timedelta(seconds=5)

    clock.advance(5)
    board = client.get("/api/arenas", headers=h1).json()
    assert board["open"] == []
    assert board["can_create"] is True
    result = board["recent"][0]
    assert result["id"] == arena["id"]
    assert result["status"] == "finished"
    assert result["prize_pool"] == "3.00"
    # Тикет 2.5M при банке 3M (2M + 1M) → выигрывает второй игрок.
    assert result["winner"]["name"] == "Игрок Б"
    assert result["winner"]["index"] == 1
    assert result["winner"]["is_me"] is False
    assert client.get("/api/me", headers=h2).json()["balance"] == "21.00"
    assert client.get("/api/me", headers=h1).json()["balance"] == "19.00"


def test_legacy_arena_with_stake_gets_countdown(client: TestClient, app) -> None:
    from sqlalchemy import select

    from backend.models import Arena

    _, h1 = make_guest(client, "Старый игрок")
    assert topup(client, h1, "10") == "10.00"
    arena_id = client.get("/api/arenas", headers=h1).json()["open"][0]["id"]

    with app.state.SessionLocal() as db:
        arena = db.scalar(select(Arena).where(Arena.id == arena_id))
        assert arena is not None
        # Состояние до обновления: ставка уже в банке, но обратного отсчёта ещё нет.
        arena.prize_pool_micro = 2_000_000
        arena.starts_at = None
        db.commit()

        game.schedule_legacy_arenas(db, app.state.settings)

        db.expire_all()
        updated = db.get(Arena, arena_id)
        assert updated is not None
        assert updated.starts_at is not None
        delta = updated.starts_at.replace(tzinfo=timezone.utc) - game.utcnow()
        assert timedelta(seconds=15) < delta <= timedelta(seconds=20)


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


def test_create_arena_auto_title_and_limits(client: TestClient, app) -> None:
    # Подготовим состояние «все арены заполнены», не прогоняя 9 входов.
    from sqlalchemy import update

    SessionLocal = app.state.SessionLocal
    with SessionLocal() as db:
        from backend.models import Arena

        db.execute(update(Arena).where(Arena.status == "waiting").values(status="finished"))
        db.commit()

    _, headers = make_guest(client, "Создатель")
    assert topup(client, headers, "10") == "10.00"

    # min_stake ниже лимита / выше лимита / неверное число игроков.
    bad_min = client.post(
        "/api/arenas",
        json={"min_stake": "0.5", "max_players": 2, "stake": "1"},
        headers=headers,
    )
    assert bad_min.status_code == 400
    bad_players = client.post(
        "/api/arenas",
        json={"min_stake": "1", "max_players": 5, "stake": "1"},
        headers=headers,
    )
    assert bad_players.status_code in (400, 422)
    bad_stake = client.post(
        "/api/arenas",
        json={"min_stake": "2", "max_players": 2, "stake": "1"},
        headers=headers,
    )
    assert bad_stake.status_code == 400

    created = client.post(
        "/api/arenas",
        json={"title": "   ", "min_stake": "2", "max_players": 3, "stake": "4"},
        headers=headers,
    )
    assert created.status_code == 200, created.text
    arena = created.json()["arena"]
    assert arena["title"] == "Арена Создатель"
    assert arena["min_stake"] == "2.00"
    assert arena["max_stake"] == "20.00"
    assert arena["max_players"] == 3
    assert created.json()["balance"] == "6.00"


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

    # Вернули сумму — теперь зачисляется ровно один раз.
    fake.invoices[remote_id]["amount"] = "5"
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
