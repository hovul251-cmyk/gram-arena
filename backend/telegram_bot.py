from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from .crypto_pay import USER_AGENT


class TelegramError(Exception):
    """Ошибка обращения к Telegram Bot API."""


class TelegramBotClient:
    """Минимальный клиент Bot API: отправка сообщений пользователю от имени бота."""

    def __init__(
        self,
        token: str,
        api_url: str = "https://api.telegram.org",
        timeout: int = 15,
        user_agent: str = USER_AGENT,
    ):
        self.token = token.strip()
        self.api_url = api_url.rstrip("/")
        self.timeout = timeout
        self.user_agent = user_agent

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    def _call(self, method: str, payload: dict[str, Any]) -> Any:
        if not self.enabled:
            raise TelegramError("Telegram-бот не настроен")
        request = urllib.request.Request(
            f"{self.api_url}/bot{self.token}/{method}",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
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
            raise TelegramError(f"Telegram Bot API вернул HTTP {exc.code}") from exc
        except Exception as exc:  # noqa: BLE001
            raise TelegramError("Не удалось связаться с Telegram Bot API") from exc

        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as exc:
            raise TelegramError("Telegram Bot API вернул некорректный ответ") from exc

        if not isinstance(parsed, dict) or not parsed.get("ok"):
            description = str(parsed.get("description", "") or "") if isinstance(parsed, dict) else ""
            raise TelegramError(description or "Telegram Bot API отклонил запрос")
        return parsed.get("result")

    def get_user_gifts(
        self, user_id: int, *, offset: str = "", limit: int = 100
    ) -> dict[str, Any]:
        """Подарки, которыми владеет пользователь (включая полученные с комментарием)."""
        payload: dict[str, Any] = {"user_id": int(user_id), "limit": int(limit)}
        if offset:
            payload["offset"] = offset
        result = self._call("getUserGifts", payload)
        return result if isinstance(result, dict) else {"total_count": 0, "gifts": []}

    def get_chat_gifts(
        self, chat_id: int | str, *, offset: str = "", limit: int = 100
    ) -> dict[str, Any]:
        """Подарки, которыми владеет канал/чат (бот должен видеть их в чате)."""
        payload: dict[str, Any] = {"chat_id": chat_id, "limit": int(limit)}
        if offset:
            payload["offset"] = offset
        result = self._call("getChatGifts", payload)
        return result if isinstance(result, dict) else {"total_count": 0, "gifts": []}

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        button_text: str | None = None,
        button_url: str | None = None,
        disable_notification: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": int(chat_id),
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "disable_notification": disable_notification,
        }
        if button_text and button_url:
            payload["reply_markup"] = {
                "inline_keyboard": [[{"text": button_text, "url": button_url}]]
            }
        result = self._call("sendMessage", payload)
        return result if isinstance(result, dict) else {"ok": True}

    def set_profile_photo(self, photo: bytes, filename: str = "bot-avatar.png") -> bool:
        """
        Устанавливает аватарку бота через setMyProfilePhoto (multipart/form-data).
        Файл каждый раз загружается заново: Telegram не принимает повторно тот же file_id.
        """
        if not self.enabled:
            raise TelegramError("Telegram-бот не настроен")
        boundary = "----arena" + uuid.uuid4().hex
        photo_field = json.dumps(
            {"type": "static", "photo": "attach://avatar"},
            ensure_ascii=False,
        ).encode("utf-8")
        parts: list[bytes] = []
        parts.append(
            (
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="photo"\r\n'
                "Content-Type: application/json\r\n\r\n"
            ).encode("utf-8")
            + photo_field
            + b"\r\n"
        )
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="avatar"; filename="{filename}"\r\n'
                "Content-Type: image/png\r\n\r\n"
            ).encode("utf-8")
            + photo
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        request = urllib.request.Request(
            f"{self.api_url}/bot{self.token}/setMyProfilePhoto",
            data=b"".join(parts),
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Accept": "application/json",
                "User-Agent": self.user_agent,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout + 10) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raise TelegramError(f"Telegram Bot API вернул HTTP {exc.code}") from exc
        except Exception as exc:  # noqa: BLE001
            raise TelegramError("Не удалось связаться с Telegram Bot API") from exc

        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as exc:
            raise TelegramError("Telegram Bot API вернул некорректный ответ") from exc
        if not isinstance(parsed, dict) or not parsed.get("ok"):
            description = str(parsed.get("description", "") or "") if isinstance(parsed, dict) else ""
            raise TelegramError(description or "Telegram Bot API отклонил запрос")
        return True


def apply_bot_avatar(telegram: TelegramBotClient | None, path: str) -> bool:
    """Пробует установить аватарку бота из файла. Никогда не роняет запуск приложения."""
    if telegram is None or not telegram.enabled or not path:
        return False
    photo_path = Path(path)
    if not photo_path.is_file():
        return False
    try:
        telegram.set_profile_photo(photo_path.read_bytes(), filename=photo_path.name)
        return True
    except (TelegramError, OSError):
        return False
