from __future__ import annotations


class AppError(Exception):
    """Ошибка бизнес-логики с кодом для клиента."""

    def __init__(self, message: str, code: str = "bad_request", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
