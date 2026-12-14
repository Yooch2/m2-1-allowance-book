"""데이터 구조와 입력 검증.

여기서는 파일도 화면도 건드리지 않는다. 값이 규칙에 맞는지만 본다.
타입 힌트를 붙여 둔 덕에 'date 는 str, amount 는 int, tags 는 list[str]'
라는 계약이 함수 시그니처만 봐도 드러난다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date as _date
from typing import Any, Literal

from .errors import ValidationError

TxType = Literal["income", "expense"]
TX_TYPES: tuple[str, ...] = ("income", "expense")

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")


@dataclass
class Transaction:
    """거래 내역 한 건."""

    id: str
    date: str  # YYYY-MM-DD
    type: str  # income | expense
    category: str
    amount: int  # 양수
    memo: str = ""
    tags: list[str] = field(default_factory=list)

    @property
    def month(self) -> str:
        """YYYY-MM. 월별 요약에서 쓴다."""
        return self.date[:7]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "date": self.date,
            "type": self.type,
            "category": self.category,
            "amount": self.amount,
            "memo": self.memo,
            "tags": self.tags,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Transaction:
        """저장 파일 한 줄을 객체로. 필드가 빠져 있으면 ValidationError."""
        try:
            return cls(
                id=str(raw["id"]),
                date=str(raw["date"]),
                type=str(raw["type"]),
                category=str(raw["category"]),
                amount=int(raw["amount"]),
                memo=str(raw.get("memo", "")),
                tags=[str(t) for t in raw.get("tags", [])],
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationError(
                f"거래 데이터를 읽을 수 없습니다: {raw!r}",
                "저장 파일이 손상됐을 수 있습니다. 백업본으로 되돌려 보세요.",
            ) from exc


@dataclass
class Budget:
    """한 달 예산."""

    month: str  # YYYY-MM
    amount: int

    def to_dict(self) -> dict[str, Any]:
        return {"month": self.month, "amount": self.amount}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Budget:
        return cls(month=str(raw["month"]), amount=int(raw["amount"]))


@dataclass
class RecurringRule:
    """월급·월세처럼 매달 같은 날 반복되는 내역의 규칙."""

    id: str
    day: int  # 1~28
    type: str
    category: str
    amount: int
    memo: str = ""
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "day": self.day,
            "type": self.type,
            "category": self.category,
            "amount": self.amount,
            "memo": self.memo,
            "tags": self.tags,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> RecurringRule:
        return cls(
            id=str(raw["id"]),
            day=int(raw["day"]),
            type=str(raw["type"]),
            category=str(raw["category"]),
            amount=int(raw["amount"]),
            memo=str(raw.get("memo", "")),
            tags=[str(t) for t in raw.get("tags", [])],
        )


# ---------------------------------------------------------------- 입력 검증
# 전부 '올바른 값을 돌려주거나 ValidationError 를 던지거나' 둘 중 하나다.
# 대화형 입력에서는 이 오류를 잡아 재입력을 요구하고,
# 옵션 입력에서는 그대로 올려보내 프로그램을 1번 코드로 끝낸다.


def parse_date(raw: str) -> str:
    """YYYY-MM-DD 형식이면서 달력에 실제로 있는 날짜인지 본다."""
    text = raw.strip()
    if not DATE_RE.match(text):
        raise ValidationError(
            "날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).", "예: 2024-01-15"
        )
    try:
        _date.fromisoformat(text)
    except ValueError as exc:
        # 자리수는 맞지만 13월이나 2월 30일처럼 달력에 없는 날짜인 경우
        raise ValidationError(
            "날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).",
            f"예: 2024-01-15 / 달력에 없는 날짜입니다 (입력값: {text})",
        ) from exc
    return text


def parse_month(raw: str) -> str:
    """YYYY-MM 형식인지 본다."""
    text = raw.strip()
    if not MONTH_RE.match(text):
        raise ValidationError(
            "월 형식이 올바르지 않습니다 (YYYY-MM).", "예: --month 2024-01"
        )
    month = int(text[5:7])
    if not 1 <= month <= 12:
        raise ValidationError(f"{month}월은 없습니다.", "01~12 사이로 입력하세요.")
    return text


def parse_type(raw: str) -> str:
    """income / expense 둘 중 하나인지 본다."""
    text = raw.strip().lower()
    if text not in TX_TYPES:
        raise ValidationError(
            f"타입은 income 또는 expense 여야 합니다 (입력값: {raw}).",
            "수입이면 income, 지출이면 expense 입니다.",
        )
    return text


def parse_amount(raw: str | int) -> int:
    """양의 정수인지 본다. 0과 음수는 막는다."""
    text = str(raw).strip().replace(",", "")
    try:
        value = int(text)
    except ValueError as exc:
        raise ValidationError(
            f"금액은 숫자여야 합니다 (입력값: {raw}).", "예: 15000"
        ) from exc
    if value <= 0:
        raise ValidationError(
            f"금액은 0보다 커야 합니다 (입력값: {value}).",
            "지출도 양수로 적고, 수입/지출은 type 으로 구분합니다.",
        )
    return value


def parse_tags(raw: str) -> list[str]:
    """쉼표로 구분된 문자열을 태그 목록으로. 빈 입력은 빈 목록."""
    return [t.strip() for t in raw.split(",") if t.strip()]


def parse_day(raw: str | int) -> int:
    """반복 내역의 '매달 N일'. 모든 달에 있는 1~28 로 제한한다."""
    try:
        value = int(str(raw).strip())
    except ValueError as exc:
        raise ValidationError(f"일자는 숫자여야 합니다 (입력값: {raw}).", "예: 25") from exc
    if not 1 <= value <= 28:
        raise ValidationError(
            f"일자는 1~28 사이여야 합니다 (입력값: {value}).",
            "2월에도 있는 날짜만 허용합니다.",
        )
    return value
