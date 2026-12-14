"""업무 규칙 계층.

저장소는 '파일을 어떻게 읽고 쓰는가'만 알고, CLI 는 '무엇을 묻고 보여주는가'만
안다. 그 사이에서 '카테고리가 등록돼 있어야 추가할 수 있다', '검색 조건이 이러면
이 거래가 걸린다' 같은 규칙을 담당하는 게 이 계층이다.
덕분에 같은 규칙을 CLI 가 아닌 다른 입구(웹, 테스트)에서도 그대로 쓸 수 있다.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from dataclasses import dataclass

from .decorators import log_call, timed
from .errors import ValidationError
from .models import (
    Transaction,
    parse_amount,
    parse_date,
    parse_month,
    parse_tags,
    parse_type,
)
from .storage import BudgetStore, CategoryStore, TransactionRepository


@dataclass
class SearchFilter:
    """search 명령의 조건 묶음. 비어 있는 항목은 '따지지 않음'."""

    date_from: str | None = None
    date_to: str | None = None
    category: str | None = None
    type: str | None = None
    keyword: str | None = None  # 메모 부분 일치
    tag: str | None = None

    def matches(self, tx: Transaction) -> bool:
        """거래 한 건이 조건을 모두 만족하는지.

        날짜는 YYYY-MM-DD 로 자리수가 고정이라 문자열 비교만으로 대소가 맞는다.
        """
        if self.date_from and tx.date < self.date_from:
            return False
        if self.date_to and tx.date > self.date_to:
            return False
        if self.category and tx.category != self.category:
            return False
        if self.type and tx.type != self.type:
            return False
        if self.keyword and self.keyword.lower() not in tx.memo.lower():
            return False
        if self.tag and self.tag not in tx.tags:
            return False
        return True

    def is_empty(self) -> bool:
        return not any(
            (self.date_from, self.date_to, self.category, self.type, self.keyword, self.tag)
        )


class TransactionService:
    """거래 추가·수정·삭제·조회의 업무 규칙."""

    def __init__(self, repo: TransactionRepository, categories: CategoryStore) -> None:
        self.repo = repo
        self.categories = categories

    @log_call
    def create(
        self,
        *,
        date: str,
        type: str,
        category: str,
        amount: str | int,
        memo: str = "",
        tags: str | list[str] = "",
    ) -> Transaction:
        """입력값을 검증해 거래를 저장하고, 만들어진 거래를 돌려준다.

        문자열을 받아 검증까지 여기서 하므로, 대화형 입력이든 CSV 한 줄이든
        같은 규칙을 통과한다.
        """
        tx = Transaction(
            id=self.repo.next_id(),
            date=parse_date(date),
            type=parse_type(type),
            category=self._require_category(category),
            amount=parse_amount(amount),
            memo=memo.strip(),
            tags=tags if isinstance(tags, list) else parse_tags(tags),
        )
        return self.repo.add(tx)

    @log_call
    def update(
        self,
        tx_id: str,
        *,
        date: str | None = None,
        type: str | None = None,
        category: str | None = None,
        amount: str | int | None = None,
        memo: str | None = None,
        tags: str | None = None,
    ) -> Transaction:
        """주어진 필드만 바꾼다. None 인 필드는 손대지 않는다.

        없는 id 면 저장소가 NotFoundError 를 올린다.
        """
        tx = self.repo.get(tx_id)
        if all(v is None for v in (date, type, category, amount, memo, tags)):
            raise ValidationError(
                "수정할 항목이 하나도 없습니다.",
                "--amount 20000 처럼 바꿀 필드를 함께 적으세요.",
            )
        if date is not None:
            tx.date = parse_date(date)
        if type is not None:
            tx.type = parse_type(type)
        if category is not None:
            tx.category = self._require_category(category)
        if amount is not None:
            tx.amount = parse_amount(amount)
        if memo is not None:
            tx.memo = memo.strip()
        if tags is not None:
            tx.tags = parse_tags(tags)
        self.repo.replace(tx_id, tx)
        return tx

    @log_call
    def delete(self, tx_id: str) -> None:
        self.repo.delete(tx_id)

    def latest(self, limit: int | None = None) -> Iterator[Transaction]:
        """최신순 목록. limit 를 주면 그만큼만 읽고 멈춘다."""
        stream = self.repo.iter_latest()
        return itertools.islice(stream, limit) if limit else stream

    def search(
        self, conditions: SearchFilter, limit: int | None = None
    ) -> Iterator[Transaction]:
        """조건에 맞는 거래를 최신순으로 넘긴다.

        역순 스트림 위에 제너레이터 식으로 필터를 얹었을 뿐이라
        결과를 리스트로 모으지 않는다. 조건에 맞는 게 금방 limit 만큼
        나오면 파일 앞쪽은 아예 읽지 않는다.
        """
        stream = (tx for tx in self.repo.iter_latest() if conditions.matches(tx))
        return itertools.islice(stream, limit) if limit else stream

    def _require_category(self, name: str) -> str:
        """등록된 카테고리인지 확인. 아니면 등록된 목록을 힌트로 보여준다."""
        clean = name.strip()
        if not clean:
            raise ValidationError("카테고리를 입력하세요.", "예: food")
        if not self.categories.exists(clean):
            registered = ", ".join(self.categories.list()) or "(없음)"
            raise ValidationError(
                f"등록되지 않은 카테고리입니다: {clean}",
                f"등록된 카테고리: {registered} / 새로 만들려면 category add",
            )
        return clean


@dataclass
class MonthlySummary:
    """월별 요약 결과. 계산만 담고, 화면 문구는 formatting 이 만든다."""

    month: str
    count: int
    income: int
    expense: int
    top_expenses: list[tuple[str, int]]
    budget: int | None = None

    @property
    def balance(self) -> int:
        """잔액 = 총수입 - 총지출."""
        return self.income - self.expense

    @property
    def is_empty(self) -> bool:
        return self.count == 0

    @property
    def usage_rate(self) -> float | None:
        """예산 대비 사용률(%). 예산이 없으면 None."""
        if not self.budget:
            return None
        return round(self.expense / self.budget * 100, 1)

    @property
    def is_over_budget(self) -> bool:
        return self.budget is not None and self.expense > self.budget

    @property
    def over_amount(self) -> int:
        """예산을 넘긴 금액. 넘지 않았으면 0."""
        if not self.is_over_budget or self.budget is None:
            return 0
        return self.expense - self.budget


class BudgetService:
    """월별 집계와 예산 규칙."""

    def __init__(self, repo: TransactionRepository, budgets: BudgetStore) -> None:
        self.repo = repo
        self.budgets = budgets

    @log_call
    def set_budget(self, month: str, amount: str | int) -> int:
        """그 달 예산을 저장하고 저장된 금액을 돌려준다."""
        value = parse_amount(amount)
        self.budgets.set(parse_month(month), value)
        return value

    @timed
    @log_call
    def summarize(self, month: str, top_n: int = 3) -> MonthlySummary:
        """한 달치 수입·지출·카테고리별 지출 TOP N 을 집계한다.

        합계를 내는 데는 순서가 필요 없으므로 정렬 없이 순방향으로 한 번만 훑는다.
        거래를 리스트에 모으지 않고 숫자만 누적하므로, 거래가 몇만 건이어도
        메모리에 남는 건 카테고리 개수만큼의 작은 사전 하나뿐이다.
        """
        target = parse_month(month)
        count = income = expense = 0
        by_category: dict[str, int] = {}

        for tx in self.repo.iter_all():
            if tx.month != target:
                continue
            count += 1
            if tx.type == "income":
                income += tx.amount
            else:
                expense += tx.amount
                by_category[tx.category] = by_category.get(tx.category, 0) + tx.amount

        if top_n < 1:
            raise ValidationError("--top 은 1 이상이어야 합니다.", "예: --top 3")

        # 금액 내림차순, 같으면 이름순으로 고정해 출력이 매번 같게 한다
        ranked = sorted(by_category.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]
        budget = self.budgets.get(target)

        return MonthlySummary(
            month=target,
            count=count,
            income=income,
            expense=expense,
            top_expenses=ranked,
            budget=budget.amount if budget else None,
        )


class CategoryService:
    """카테고리 관리 규칙.

    카테고리 목록만 보면 삭제는 한 줄 지우기지만, 그 카테고리를 쓰던 거래가
    남아 있으면 목록에 없는 카테고리를 가리키는 내역이 생긴다. 그래서 거래
    저장소까지 함께 보는 이 계층이 삭제 정책을 들고 있다.
    """

    def __init__(self, categories: CategoryStore, repo: TransactionRepository) -> None:
        self.categories = categories
        self.repo = repo

    def list(self) -> list[str]:
        return self.categories.list()

    @log_call
    def add(self, name: str) -> str:
        return self.categories.add(name)

    @log_call
    def remove(self, name: str, replace_with: str | None = None) -> int:
        """카테고리 삭제. 사용 중이면 막거나, 대체 카테고리로 옮긴 뒤 지운다.

        돌려주는 값은 다른 카테고리로 옮긴 거래 건수.
        """
        clean = name.strip()
        if not self.categories.exists(clean):
            raise ValidationError(
                f"'{clean}' 카테고리가 없습니다.", "category list 로 목록을 확인하세요."
            )

        used = self.repo.count_in_category(clean)

        if used and replace_with is None:
            raise ValidationError(
                f"'{clean}' 카테고리를 쓰는 거래가 {used}건 있어 삭제할 수 없습니다.",
                f"남길 카테고리로 옮기려면 category remove {clean} --replace-with <카테고리>",
            )

        moved = 0
        if used and replace_with is not None:
            target = replace_with.strip()
            if target == clean:
                raise ValidationError(
                    "대체 카테고리가 삭제할 카테고리와 같습니다.",
                    "다른 카테고리 이름을 적으세요.",
                )
            if not self.categories.exists(target):
                registered = ", ".join(self.categories.list())
                raise ValidationError(
                    f"대체 카테고리가 등록돼 있지 않습니다: {target}",
                    f"등록된 카테고리: {registered}",
                )
            moved = self.repo.rename_category(clean, target)

        self.categories.remove(clean)
        return moved
