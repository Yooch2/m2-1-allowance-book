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

from .decorators import log_call
from .errors import ValidationError
from .models import (
    Transaction,
    parse_amount,
    parse_date,
    parse_tags,
    parse_type,
)
from .storage import CategoryStore, TransactionRepository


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
