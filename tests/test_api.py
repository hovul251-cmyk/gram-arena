from __future__ import annotations

import hashlib
import hmac
import json
import time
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


def test_arena_flow_weights_creation_and_full_cycle(client: TestClient, monkeypatch) -> None:
    tokens = iter([0, 3_500_000, 0, 0])
    monkeypatch.setattr(game.secrets, "randbelow", lambda total: next(tokens))

    _, h1 = make_guest(client, "Игрок А")
    _, h2 = make_guest(client, "Игрок Б")
    assert topup(client, h1, "20") == "20.00"
    assert topup(client, h2, "20") == "20.00"

    open_arenas = client.get("/api/arenas", headers=h1).json()["open"]
    arena1, arena2, arena3 = [arena["id"] for arena in open_arenas]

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

    # Первый игрок входит в стартовую арену: банк 2 USDT, арена ждёт второго.
    joined = client.post(f"/api/arenas/{arena1}/join", json={"stake": "2"}, headers=h1)
    assert joined.status_code == 200, joined.text
    joined_data = joined.json()
    assert joined_data["balance"] == "18.00"
    assert joined_data["just_finished"] is False
    assert joined_data["arena"]["status"] == "waiting"
    assert joined_data["arena"]["players_count"] == 1
    assert joined_data["arena"]["prize_pool"] == "2.00"

    duplicate = client.post(f"/api/arenas/{arena1}/join", json={"stake": "1"}, headers=h1)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "already_joined"

    # Второй игрок входит со ставкой 1 USDT. Тикет 0 → выигрывает первый (ставка 2 из банка 3).
    finished = client.post(f"/api/arenas/{arena1}/join", json={"stake": "1"}, headers=h2)
    assert finished.status_code == 200, finished.text
    finished_data = finished.json()
    assert finished_data["just_finished"] is True
    assert finished_data["you_won"] is False
    assert finished_data["balance"] == "19.00"
    result = finished_data["arena"]
    assert result["status"] == "finished"
    assert result["prize_pool"] == "3.00"
    assert result["winner"]["name"] == "Игрок А"
    assert result["winner"]["stake"] == "2.00"
    assert result["winner"]["is_me"] is False
    chances = {p["name"]: p["chance"] for p in result["participants"]}
    assert chances == {"Игрок А": 66.67, "Игрок Б": 33.33}

    me1 = client.get("/api/me", headers=h1).json()
    assert me1["balance"] == "21.00"
    assert me1["transactions"][0]["kind"] == "arena_win"
    assert me1["transactions"][0]["amount"] == "3.00"
    assert [t["kind"] for t in me1["transactions"]].count("arena_entry") == 1

    closed = client.post(f"/api/arenas/{arena1}/join", json={"stake": "1"}, headers=h2)
    assert closed.status_code == 409
    assert closed.json()["error"]["code"] == "arena_closed"

    # Средняя арена: 3 игрока. Игрок Б ставит 4, Игрок А — 6. Тикет 3.5M → выигрывает Б,
    # хотя его ставка меньше: шанс зависит от доли, но исход случаен.
    assert client.post(f"/api/arenas/{arena2}/join", json={"stake": "4"}, headers=h2).status_code == 200
    assert client.post(f"/api/arenas/{arena2}/join", json={"stake": "6"}, headers=h1).status_code == 200
    assert client.get("/api/arenas", headers=h1).json()["can_create"] is False

    _, h3 = make_guest(client, "Игрок В")
    assert topup(client, h3, "3") == "3.00"
    arena2_end = client.post(f"/api/arenas/{arena2}/join", json={"stake": "3"}, headers=h3)
    assert arena2_end.status_code == 200, arena2_end.text
    arena2_result = arena2_end.json()["arena"]
    assert arena2_result["status"] == "finished"
    assert arena2_result["prize_pool"] == "13.00"
    assert arena2_result["winner"]["name"] == "Игрок Б"
    assert arena2_end.json()["you_won"] is False
    assert arena2_end.json()["balance"] == "0.00"
    assert client.get("/api/me", headers=h2).json()["balance"] == "28.00"

    # Крупная арена: 4 игрока. Заполняем её четырьмя новыми участниками.
    extra_headers = []
    for index in range(4):
        _, headers = make_guest(client, f"Титан {index + 1}")
        assert topup(client, headers, "10") == "10.00"
        extra_headers.append(headers)
    for index, headers in enumerate(extra_headers):
        response = client.post(f"/api/arenas/{arena3}/join", json={"stake": "10"}, headers=headers)
        assert response.status_code == 200, response.text
        if index == 3:
            data = response.json()
            assert data["just_finished"] is True
            assert data["you_won"] is False
            assert data["balance"] == "0.00"
            assert data["arena"]["prize_pool"] == "40.00"
            assert data["arena"]["winner"]["name"] == "Титан 1"
    assert client.get("/api/me", headers=extra_headers[0]).json()["balance"] == "40.00"

    # Все три стартовые арены заполнены → можно создать свою.
    board = client.get("/api/arenas", headers=h1).json()
    assert board["open"] == []
    assert board["can_create"] is True
    assert len(board["recent"]) == 3

    created = client.post(
        "/api/arenas",
        json={"title": "Вечерняя арена", "min_stake": "1", "max_players": 2, "stake": "2"},
        headers=h1,
    )
    assert created.status_code == 200, created.text
    created_data = created.json()
    assert created_data["balance"] == "13.00"  # 21 - 6 + 3? Проверим фактический баланс ниже.
    arena = created_data["arena"]
    assert arena["title"] == "Вечерняя арена"
    assert arena["status"] == "waiting"
    assert arena["is_seed"] is False
    assert arena["created_by_me"] is True
    assert arena["players_count"] == 1
    assert arena["participants"][0]["is_me"] is True
    assert arena["prize_pool"] == "2.00"

    board = client.get("/api/arenas", headers=h1).json()
    assert board["can_create"] is False
    assert len(board["open"]) == 1

    # Второй игрок заполняет пользовательскую арену.
    join_created = client.post(f"/api/arenas/{arena['id']}/join", json={"stake": "1"}, headers=h2)
    assert join_created.status_code == 200, join_created.text
    assert join_created.json()["just_finished"] is True
    assert join_created.json()["arena"]["status"] == "finished"
    assert join_created.json()["arena"]["prize_pool"] == "3.00"
    assert client.get("/api/arenas", headers=h1).json()["can_create"] is True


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
