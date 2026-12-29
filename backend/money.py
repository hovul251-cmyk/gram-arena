from __future__ import annotations

from decimal import Decimal, InvalidOperation

from .config import MICRO
from .errors import AppError


def format_micro(micro: int) -> str:
    return f"{Decimal(micro) / MICRO:.2f}"


def parse_usdt_micro(
    value: Decimal | str | int,
    *,
    min_micro: int = 0,
    max_micro: int | None = None,
    field: str = "Сумма",
    code: str = "invalid_amount",
) -> int:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise AppError(f"{field}: некорректное число.", code) from exc

    if not amount.is_finite() or amount <= 0:
        raise AppError(f"{field} должна быть больше нуля.", code)

    try:
        quantized = amount.quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise AppError(f"{field}: слишком большое число.", code) from exc

    if quantized != amount:
        raise AppError(f"{field}: не более двух знаков после запятой.", code)

    micro = int(quantized * MICRO)
    if micro < min_micro:
        raise AppError(
            f"{field} должна быть не меньше {format_micro(min_micro)} USDT.",
            code,
        )
    if max_micro is not None and micro > max_micro:
        raise AppError(
            f"{field} не может превышать {format_micro(max_micro)} USDT.",
            code,
        )
    return micro
