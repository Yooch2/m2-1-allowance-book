"""콘솔 출력 포맷.

외부 라이브러리 없이 문자열만으로 열을 맞춘다. 한글은 터미널에서 두 칸을 쓰기
때문에 len() 으로 세면 한글이 섞인 열이 어긋난다. 그래서 글자마다 동아시아
문자 폭을 확인해 실제 차지하는 칸 수로 계산한다.

열 폭은 데이터에 맞춰 늘리지 않고 고정값을 쓴다. 폭을 맞추려면 모든 행을
먼저 모아 봐야 하는데, 그러면 list/search 의 제너레이터 스트리밍이 깨지기
때문이다. 고정 폭이면 거래 한 건을 읽는 즉시 한 줄을 출력할 수 있다.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Iterator

from .models import Budget, RecurringRule, Transaction
from .services import MonthlySummary

# (제목, 폭, 우측정렬 여부)
TX_COLUMNS: tuple[tuple[str, int, bool], ...] = (
    ("ID", 9, False),
    ("날짜", 10, False),
    ("타입", 7, False),
    ("카테고리", 12, False),
    ("금액", 14, True),
    ("메모", 0, False),  # 폭 0 = 마지막 열, 남은 만큼 그대로
)


def display_width(text: str) -> int:
    """터미널에서 차지하는 칸 수. 한글·한자·전각 문자는 2칸으로 센다."""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def pad(text: str, width: int, right: bool = False) -> str:
    """칸 수 기준으로 공백을 채운다. 이미 폭을 넘으면 자르지 않고 그대로 둔다."""
    gap = width - display_width(text)
    if gap <= 0:
        return text
    return " " * gap + text if right else text + " " * gap


def format_won(amount: int) -> str:
    """15000 -> '15,000원'."""
    return f"{amount:,}원"


def header_lines() -> list[str]:
    """거래 표의 제목 줄과 구분선."""
    titles = " | ".join(
        pad(title, width, right) if width else title for title, width, right in TX_COLUMNS
    )
    # 폭 0인 마지막 열은 제목 길이에 맞춘다 (한글 제목은 글자당 2칸)
    rule = "-+-".join(
        "-" * (width or display_width(title)) for title, width, _ in TX_COLUMNS
    )
    return [titles, rule]


def format_transaction(tx: Transaction) -> str:
    """거래 한 건을 표의 한 줄로."""
    memo = tx.memo
    if tx.tags:
        memo = f"{memo} {' '.join('#' + t for t in tx.tags)}".strip()
    cells = (
        pad(tx.id, 9),
        pad(tx.date, 10),
        pad(tx.type, 7),
        pad(tx.category, 12),
        pad(format_won(tx.amount), 14, right=True),
        memo,
    )
    return " | ".join(cells).rstrip()


def render_transactions(transactions: Iterable[Transaction]) -> Iterator[str]:
    """거래 목록을 출력할 줄들로 바꾼다 (제너레이터).

    첫 거래가 들어올 때까지 제목 줄도 내보내지 않으므로,
    결과가 0건이면 '없음' 문구만 깔끔히 뜬다.
    """
    printed_header = False
    count = 0
    for tx in transactions:
        if not printed_header:
            yield from header_lines()
            printed_header = True
        count += 1
        yield format_transaction(tx)
    if count:
        yield f"({count}건)"
    else:
        yield "[안내] 조건에 맞는 거래가 없습니다."


def render_summary(summary: MonthlySummary) -> Iterator[str]:
    """월별 요약을 출력할 줄들로 바꾼다."""
    yield f"[{summary.month}] 월별 요약"
    if summary.is_empty:
        yield "[안내] 데이터 없음 - 이 달에 등록된 거래가 없습니다."
        if summary.budget is not None:
            yield f"예산: {format_won(summary.budget)} (사용률 0.0%)"
        return

    yield f"총 수입: {format_won(summary.income)}"
    yield f"총 지출: {format_won(summary.expense)}"
    yield f"잔액: {format_won(summary.balance)}"

    if summary.budget is not None:
        yield f"예산: {format_won(summary.budget)} (사용률 {summary.usage_rate}%)"
        if summary.is_over_budget:
            yield f"[경고] 예산을 {format_won(summary.over_amount)} 초과했습니다."

    if summary.top_expenses:
        yield f"지출 TOP {len(summary.top_expenses)}"
        for rank, (category, amount) in enumerate(summary.top_expenses, 1):
            yield f"{rank}) {pad(category, 12)} {pad(format_won(amount), 14, right=True)}"
    else:
        yield "지출 내역이 없습니다."


def render_budgets(budgets: list[Budget]) -> Iterator[str]:
    """예산 목록을 출력할 줄들로 바꾼다."""
    if not budgets:
        yield "[안내] 설정된 예산이 없습니다."
        yield "[힌트] budget set --month 2024-01 --amount 500000"
        return
    yield f"{pad('월', 9)} | {pad('예산', 14, right=True)}"
    yield f"{'-' * 9}-+-{'-' * 14}"
    for budget in budgets:
        yield f"{pad(budget.month, 9)} | {pad(format_won(budget.amount), 14, right=True)}"


def render_categories(names: list[str]) -> Iterator[str]:
    """카테고리 목록을 출력할 줄들로 바꾼다."""
    if not names:
        yield "[안내] 등록된 카테고리가 없습니다."
        yield "[힌트] category add 로 먼저 등록하세요."
        return
    for name in names:
        yield f"- {name}"
    yield f"({len(names)}개)"


def render_rules(rules: list[RecurringRule]) -> Iterator[str]:
    """반복 내역 규칙 목록을 출력할 줄들로 바꾼다."""
    if not rules:
        yield "[안내] 등록된 반복 내역이 없습니다."
        yield "[힌트] recurring add 로 월급·월세 같은 고정 내역을 등록하세요."
        return
    yield f"{pad('ID', 6)} | {pad('매달', 6)} | {pad('타입', 7)} | {pad('카테고리', 12)} | {pad('금액', 14, right=True)} | 메모"
    yield f"{'-' * 6}-+-{'-' * 6}-+-{'-' * 7}-+-{'-' * 12}-+-{'-' * 14}-+-{'-' * 4}"
    for rule in rules:
        yield (
            f"{pad(rule.id, 6)} | {pad(f'{rule.day}일', 6)} | {pad(rule.type, 7)} | "
            f"{pad(rule.category, 12)} | {pad(format_won(rule.amount), 14, right=True)} | {rule.memo}"
        ).rstrip()
    yield f"({len(rules)}개)"
