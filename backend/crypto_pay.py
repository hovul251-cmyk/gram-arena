from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class CryptoPayError(Exception):
    """Ошибка обращения к Crypto Pay API."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "",
        ambiguous: bool = False,
        http_status: int = 0,
    ):
        super().__init__(message)
        self.code = code
        # ambiguous=True — запрос мог дойти до Crypto Pay (таймаут, обрыв, 5xx),
        # поэтому повторять списание/создание чека вслепую нельзя.
        self.ambiguous = ambiguous
        self.http_status = http_status


# HTTP-статусы и коды ошибок, при которых метод API выключен или запрещён
# для приложения целиком: пробовать другой вариант чека бессмысленно.
FORBIDDEN_CODES = {
    "FORBIDDEN",
    "METHOD_DISABLED",
    "APP_FROZEN",
    "TRANSFERS_DISABLED",
    "CHECKS_DISABLED",
    "UNAUTHORIZED",
}


def _error_from_payload(payload: object) -> tuple[str, str]:
    """Возвращает (человекочитаемая деталь, код) из тела ошибки Crypto Pay."""
    if not isinstance(payload, dict):
        return "", ""
    raw = payload.get("error")
    if not raw and isinstance(payload.get("description"), str):
        # Иногда ошибка лежит на верхнем уровне (например, у Cloudflare/шлюза).
        return str(payload["description"]), ""
    if isinstance(raw, dict):
        name = str(raw.get("name") or "").strip()
        description = str(raw.get("description") or raw.get("message") or "").strip()
        code = name or str(raw.get("code") or "").strip()
        if name and description and description != name:
            return f"{name}: {description}", code
        return description or name, code
    if isinstance(raw, str):
        return raw.strip(), raw.strip()
    return "", ""


def _detail_from_body(raw: bytes) -> tuple[str, str]:
    text = (raw or b"").decode("utf-8", "replace").strip()
    if not text:
        return "", ""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        # HTML-страницы Cloudflare и прочий мусор в сообщение не тащим.
        if text.startswith("<"):
            return "", ""
        return text[:160], ""
    return _error_from_payload(parsed)


# Cloudflare перед pay.crypt.bot отклоняет стандартный User-Agent Python-urllib
# (ошибка 1010), поэтому представляемся явно.
USER_AGENT = "ArenaBackend/1.0 (+https://github.com/hovul251-cmyk/gram-arena)"


class CryptoPayClient:
    def __init__(
        self,
        token: str,
        api_url: str = "https://pay.crypt.bot/api",
        timeout: int = 20,
        user_agent: str = USER_AGENT,
    ):
        self.token = token.strip()
        self.api_url = api_url.rstrip("/")
        self.timeout = timeout
        self.user_agent = user_agent

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    def _call(self, method: str, payload: dict[str, Any] | None = None) -> Any:
        if not self.enabled:
            raise CryptoPayError("Платёжный модуль не настроен")

        data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self.api_url}/{method}",
            data=data,
            headers={
                "Crypto-Pay-API-Token": self.token,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": self.user_agent,
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raw = b""
            try:
                raw = exc.read()
            except Exception:  # noqa: BLE001
                pass
            detail, code = _detail_from_body(raw)
            message = f"Crypto Pay вернул HTTP {exc.code}"
            if detail:
                message = f"{message}: {detail}"
            raise CryptoPayError(
                message,
                code=code,
                ambiguous=exc.code >= 500 or exc.code == 429,
                http_status=int(exc.code or 0),
            ) from exc
        except Exception as exc:  # noqa: BLE001
            raise CryptoPayError("Не удалось связаться с Crypto Pay", ambiguous=True) from exc

        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as exc:
            raise CryptoPayError("Crypto Pay вернул некорректный ответ", ambiguous=True) from exc

        if not isinstance(parsed, dict) or not parsed.get("ok"):
            description, code = _error_from_payload(parsed)
            # Явный отказ API (ok=false): операция точно не выполнена.
            raise CryptoPayError(description or "Crypto Pay отклонил запрос", code=code)

        return parsed.get("result")

    def create_invoice(
        self,
        *,
        asset: str,
        amount: str,
        description: str,
        payload: str,
        expires_in: int,
    ) -> dict[str, Any]:
        result = self._call(
            "createInvoice",
            {
                "asset": asset,
                "amount": amount,
                "description": description,
                "payload": payload,
                "expires_in": expires_in,
                "allow_comments": False,
                "allow_anonymous": False,
            },
        )
        if not isinstance(result, dict):
            raise CryptoPayError("Crypto Pay не вернул счёт")
        return result

    def delete_invoice(self, invoice_id: int) -> bool:
        """Удаляет активный счёт. Оплаченный или уже закрытый счёт удалить нельзя."""
        result = self._call("deleteInvoice", {"invoice_id": int(invoice_id)})
        return bool(result)

    def create_check(
        self,
        *,
        asset: str,
        amount: str,
        pin_to_username: str | None = None,
        pin_to_user_id: int | None = None,
    ) -> dict[str, Any]:
        """Создаёт чек (ваучер) Crypto Pay. Получатель активирует его по bot_check_url."""
        payload: dict[str, Any] = {"asset": asset, "amount": amount}
        if pin_to_username:
            payload["pin_to_username"] = pin_to_username.lstrip("@")
        if pin_to_user_id:
            payload["pin_to_user_id"] = int(pin_to_user_id)
        result = self._call("createCheck", payload)
        if not isinstance(result, dict):
            raise CryptoPayError("Crypto Pay не вернул чек", ambiguous=True)
        return result

    def get_checks(self, check_ids: list[int]) -> list[dict[str, Any]]:
        if not check_ids:
            return []
        result = self._call(
            "getChecks",
            {"check_ids": ",".join(str(item) for item in check_ids)},
        )
        if isinstance(result, dict):
            items = result.get("items", [])
        elif isinstance(result, list):
            items = result
        else:
            items = []
        return [item for item in items if isinstance(item, dict)]

    def get_invoices(self, invoice_ids: list[int]) -> list[dict[str, Any]]:
        if not invoice_ids:
            return []
        result = self._call(
            "getInvoices",
            {"invoice_ids": ",".join(str(item) for item in invoice_ids)},
        )
        if isinstance(result, dict):
            items = result.get("items", [])
        elif isinstance(result, list):
            items = result
        else:
            items = []
        return [item for item in items if isinstance(item, dict)]
