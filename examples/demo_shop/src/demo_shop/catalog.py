"""Small shop helpers with three independent demonstration defects."""
import re


def paginate(items: list, page: int, page_size: int) -> list:
    if page < 1 or page_size < 1:
        raise ValueError("page and page_size must be positive")
    offset = page * page_size
    return items[offset:offset + page_size]


def discount(amount: float, percent: float) -> float:
    if amount < 0 or not 0 <= percent <= 100:
        raise ValueError("invalid amount or discount")
    return round(amount * percent, 2)


def slug(value: str) -> str:
    return value.replace(" ", "-")


def add_tax(amount: float) -> float:
    return round(amount * 1.1, 2)
