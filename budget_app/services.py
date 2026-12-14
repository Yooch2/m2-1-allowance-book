"""업무 규칙 계층.

저장소는 '파일을 어떻게 읽고 쓰는가'만 알고, CLI 는 '무엇을 묻고 보여주는가'만
안다. 그 사이에서 '카테고리가 등록돼 있어야 추가할 수 있다', '검색 조건이 이러면
이 거래가 걸린다' 같은 규칙을 담당하는 게 이 계층이다.
덕분에 같은 규칙을 CLI 가 아닌 다른 입구(웹, 테스트)에서도 그대로 쓸 수 있다.
"""

from __future__ import annotations

import csv
import itertools
import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .decorators import log_call, timed
from .errors import NotFoundError, ValidationError
from .models import (
    RecurringRule,
    Transaction,
    parse_amount,
    parse_date,
    parse_day,
    parse_month,
    parse_tags,
    parse_type,
)
from .storage import (
    BudgetStore,
    CategoryStore,
    RecurringStore,
    TransactionRepository,
)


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
            id="",  # 실제 id 는 저장소가 락을 잡은 뒤 매긴다 (동시 추가 대비)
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


@dataclass
class ImportReport:
    """import 결과. 한 줄이 잘못돼도 멈추지 않고 세어 둔다."""

    imported: int = 0
    skipped: int = 0
    reasons: list[str] = field(default_factory=list)

    MAX_REASONS = 10

    def skip(self, line_no: int, reason: str) -> None:
        self.skipped += 1
        if len(self.reasons) < self.MAX_REASONS:
            self.reasons.append(f"{line_no}번째 줄: {reason}")


class CsvService:
    """CSV 가져오기/내보내기.

    저장 포맷은 JSONL 이지만, 주고받는 포맷은 CSV 로 고정돼 있다.
    그 변환을 여기 한 곳에 모아 두어서, 스키마가 바뀌어도 다른 계층은 안 건드린다.
    """

    # 미션에서 고정한 최소 스키마 (UTF-8, 헤더 포함)
    HEADER: tuple[str, ...] = ("date", "type", "category", "amount", "memo", "tags")
    REQUIRED: tuple[str, ...] = ("date", "type", "category", "amount")

    def __init__(self, repo: TransactionRepository, categories: CategoryStore) -> None:
        self.repo = repo
        self.categories = categories

    @timed
    @log_call
    def import_csv(self, path: Path) -> ImportReport:
        """CSV 를 읽어 거래로 등록한다.

        한 줄이 규칙에 어긋나면 그 줄만 건너뛰고 사유를 모아 둔다.
        10만 줄짜리 파일이어도 csv.DictReader 가 한 줄씩 내주고,
        그 줄을 바로 저장소로 흘려보내므로 메모리에 쌓이지 않는다.
        """
        if not path.exists():
            raise NotFoundError(
                f"파일을 찾을 수 없습니다: {path}",
                "경로를 확인하세요. 예: import --from ./samples/import_sample.csv",
            )

        report = ImportReport()
        registered = set(self.categories.list())

        # utf-8-sig 로 열어 엑셀이 붙이는 BOM 도 받아 준다
        with path.open("r", encoding="utf-8-sig", newline="") as fp:
            reader = csv.DictReader(fp)
            self._check_header(reader.fieldnames, path)

            def parsed() -> Iterator[Transaction]:
                for line_no, row in enumerate(reader, start=2):  # 1번째 줄은 헤더
                    try:
                        yield self._row_to_transaction(row, registered)
                        report.imported += 1
                    except ValidationError as err:
                        report.skip(line_no, err.reason)

            self.repo.add_many(parsed())

        return report

    @timed
    @log_call
    def export_csv(self, path: Path, conditions: SearchFilter) -> int:
        """조건에 맞는 거래를 CSV 로 저장하고 건수를 돌려준다.

        최신순 스트림을 그대로 csv.writer 에 흘려보낸다.
        여기서도 임시 파일에 먼저 쓰고 rename 으로 교체해, 내보내는 도중
        프로그램이 멈춰도 기존 파일이 반쯤 덮인 채 남지 않는다.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        count = 0
        try:
            with tmp.open("w", encoding="utf-8", newline="") as fp:
                writer = csv.writer(fp)
                writer.writerow(self.HEADER)
                for tx in self.repo.iter_latest():
                    if not conditions.matches(tx):
                        continue
                    writer.writerow(
                        [tx.date, tx.type, tx.category, tx.amount, tx.memo, ",".join(tx.tags)]
                    )
                    count += 1
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return count

    def _check_header(self, fieldnames: Sequence[str] | None, path: Path) -> None:
        """필수 컬럼이 다 있는지 본다."""
        if not fieldnames:
            raise ValidationError(
                f"CSV 에 헤더가 없습니다: {path.name}",
                f"첫 줄에 {','.join(self.HEADER)} 를 넣으세요.",
            )
        missing = [c for c in self.REQUIRED if c not in fieldnames]
        if missing:
            raise ValidationError(
                f"CSV 에 필수 컬럼이 없습니다: {', '.join(missing)}",
                f"헤더 예시: {','.join(self.HEADER)}",
            )

    def _row_to_transaction(self, row: dict[str, str], registered: set[str]) -> Transaction:
        """CSV 한 줄을 거래로. 규칙에 어긋나면 ValidationError."""
        category = (row.get("category") or "").strip()
        if category not in registered:
            raise ValidationError(
                f"등록되지 않은 카테고리입니다: {category or '(빈 값)'}"
            )
        return Transaction(
            id="",  # 실제 id 는 저장소가 이어서 매긴다
            date=parse_date(row.get("date") or ""),
            type=parse_type(row.get("type") or ""),
            category=category,
            amount=parse_amount(row.get("amount") or ""),
            memo=(row.get("memo") or "").strip(),
            tags=parse_tags(row.get("tags") or ""),
        )


@dataclass
class ApplyReport:
    """recurring apply 결과."""

    created: list[Transaction] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


class RecurringService:
    """반복 내역 규칙 관리와 특정 달 적용.

    월급·월세처럼 매달 같은 날 같은 금액이 오가는 내역을 규칙으로 등록해 두고,
    달이 바뀌면 apply 한 번으로 거래를 만든다.
    """

    def __init__(
        self,
        store: RecurringStore,
        repo: TransactionRepository,
        transactions: TransactionService,
    ) -> None:
        self.store = store
        self.repo = repo
        self.transactions = transactions

    def list(self) -> list[RecurringRule]:
        return self.store.list()

    @log_call
    def add(
        self,
        *,
        day: str | int,
        type: str,
        category: str,
        amount: str | int,
        memo: str = "",
        tags: str | list[str] = "",
    ) -> RecurringRule:
        """규칙 등록. 검증 규칙은 거래와 같은 함수를 쓴다."""
        extra = tags if isinstance(tags, list) else parse_tags(tags)
        rule = RecurringRule(
            id=self.store.next_id(),
            day=parse_day(day),
            type=parse_type(type),
            category=self.transactions._require_category(category),
            amount=parse_amount(amount),
            memo=memo.strip(),
            tags=extra,
        )
        return self.store.add(rule)

    @log_call
    def remove(self, rule_id: str) -> None:
        self.store.remove(rule_id)

    @timed
    @log_call
    def apply(self, month: str) -> ApplyReport:
        """그 달에 규칙대로 거래를 만든다.

        같은 규칙을 두 번 적용해 내역이 중복되는 걸 막으려고, 만들어진 거래에
        규칙 id 를 태그로 달아 둔다. 적용 전에 그 달 거래의 태그를 한 번 훑어
        이미 있는 규칙은 건너뛴다.
        """
        target = parse_month(month)
        rules = self.store.list()
        report = ApplyReport()
        if not rules:
            return report

        applied_ids = {
            tag
            for tx in self.repo.iter_all()
            if tx.month == target
            for tag in tx.tags
            if tag.startswith("RC-")
        }

        for rule in rules:
            if rule.id in applied_ids:
                report.skipped.append(f"{rule.id}: 이 달에 이미 적용돼 있습니다")
                continue
            try:
                tx = self.transactions.create(
                    date=f"{target}-{rule.day:02d}",
                    type=rule.type,
                    category=rule.category,
                    amount=rule.amount,
                    memo=rule.memo,
                    tags=[*rule.tags, rule.id],  # 규칙 id 를 표시로 남긴다
                )
                report.created.append(tx)
            except ValidationError as err:
                report.skipped.append(f"{rule.id}: {err.reason}")

        return report
