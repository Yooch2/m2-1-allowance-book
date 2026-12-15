"""명령어 해석과 화면 입출력.

이 계층은 '무엇을 묻고 무엇을 보여줄지'만 안다. 금액이 양수인지, 카테고리가
등록돼 있는지 같은 판단은 services 가, 파일을 어떻게 읽고 쓰는지는 storage 가
한다. 그래서 여기 있는 함수는 대부분 '입력 받기 -> 서비스 호출 -> 출력' 세 줄이다.

입력 기본 방식은 대화형(input)이고, list/search/summary/export/import/delete/
update/budget/category 는 옵션 인자 방식이다. 옵션 표기는 모두 -- 로 통일했다.
"""

from __future__ import annotations

import argparse
import calendar
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .decorators import handle_errors, setup_logging
from .errors import EXIT_OK, AppError, ValidationError
from .formatting import (
    format_transaction,
    format_won,
    render_budgets,
    render_categories,
    render_rules,
    render_summary,
    render_transactions,
)
from .models import parse_amount, parse_date, parse_day, parse_month, parse_tags, parse_type
from .services import (
    BudgetService,
    CategoryService,
    CsvService,
    RecurringService,
    SearchFilter,
    TransactionService,
)
from .storage import (
    DEFAULT_DATA_DIR,
    BudgetStore,
    CategoryStore,
    RecurringStore,
    TransactionRepository,
    backup_data_dir,
    list_backups,
    restore_data_dir,
)

DEFAULT_LIST_LIMIT = 10
DEFAULT_SEARCH_LIMIT = 20
DEFAULT_TOP_N = 3


# ------------------------------------------------------------- 조립


@dataclass
class App:
    """저장소와 서비스를 한 번에 들고 다니는 묶음."""

    data_dir: Path
    repo: TransactionRepository
    categories: CategoryStore
    budgets: BudgetStore
    recurring: RecurringStore
    transactions: TransactionService
    budget_service: BudgetService
    category_service: CategoryService
    csv_service: CsvService
    recurring_service: RecurringService


def build_app(data_dir: Path) -> App:
    """저장 폴더를 열어 저장소와 서비스를 조립한다.

    저장 파일이 없으면 여기서 만든다. 카테고리는 비어 있으면 기본값
    (food, transport, rent, etc)을 깔아 주고 그 사실을 안내한다.
    """
    repo = TransactionRepository(data_dir)
    categories = CategoryStore(data_dir)
    budgets = BudgetStore(data_dir)
    recurring = RecurringStore(data_dir)

    created: list[str] = []
    if repo.ensure_initialized():
        created.append(repo.FILENAME)
    if categories.ensure_initialized():
        created.append(f"{categories.FILENAME} (기본 카테고리 생성)")
    if budgets.ensure_initialized():
        created.append(budgets.FILENAME)
    if recurring.ensure_initialized():
        created.append(recurring.FILENAME)
    if created:
        print(f"[안내] 저장 파일을 새로 만들었습니다: {', '.join(created)}")
        print(f"[안내] 저장 위치: {data_dir.resolve()}")

    transactions = TransactionService(repo, categories)
    return App(
        data_dir=data_dir,
        repo=repo,
        categories=categories,
        budgets=budgets,
        recurring=recurring,
        transactions=transactions,
        budget_service=BudgetService(repo, budgets),
        category_service=CategoryService(categories, repo),
        csv_service=CsvService(repo, categories),
        recurring_service=RecurringService(recurring, repo, transactions),
    )


# ------------------------------------------------------------- 입출력 도우미


def emit(lines: Iterable[str]) -> None:
    """제너레이터로 넘어온 줄을 받는 족족 출력한다."""
    for line in lines:
        print(line)


def ask(
    prompt: str,
    parse: Callable[[str], Any],
    *,
    allow_empty: bool = False,
    default: Any = "",
) -> Any:
    """검증을 통과할 때까지 다시 묻는다.

    ValidationError 는 재입력 요구로 받아 주고, 그 외 오류는 그대로 올린다.
    Ctrl+D 로 입력이 끊기면 조용히 끝내지 않고 오류로 알린다.
    """
    while True:
        try:
            raw = input(prompt)
        except EOFError as exc:
            raise AppError(
                "입력이 중간에 끊겼습니다.", "값을 모두 입력하거나 Ctrl+C 로 취소하세요."
            ) from exc
        if allow_empty and not raw.strip():
            return default
        try:
            return parse(raw)
        except ValidationError as err:
            print(f"[오류] {err.reason}")
            if err.hint:
                print(f"[힌트] {err.hint}")


# ------------------------------------------------------------- 명령 처리기


def cmd_add(app: App, args: argparse.Namespace) -> int:
    """거래 추가. 날짜/타입/카테고리/금액/메모/태그를 차례로 묻는다."""
    registered = app.categories.list()
    if not registered:
        raise AppError(
            "등록된 카테고리가 없습니다.",
            "category add 로 카테고리를 먼저 등록하세요.",
        )
    print(f"[안내] 등록된 카테고리: {', '.join(registered)}")

    date = ask("날짜(YYYY-MM-DD): ", parse_date)
    tx_type = ask("타입(income/expense): ", parse_type)
    category = ask("카테고리: ", app.transactions._require_category)
    amount = ask("금액(양수): ", parse_amount)
    memo = ask("메모(선택): ", str.strip, allow_empty=True)
    tags = ask("태그(쉼표로 구분, 없으면 엔터): ", parse_tags, allow_empty=True, default=[])

    tx = app.transactions.create(
        date=date, type=tx_type, category=category, amount=amount, memo=memo, tags=tags
    )
    print(f"[저장 완료] id={tx.id}")
    return EXIT_OK


def cmd_list(app: App, args: argparse.Namespace) -> int:
    """거래 목록을 최신순으로 출력한다."""
    if args.limit < 1:
        raise ValidationError("--limit 은 1 이상이어야 합니다.", "예: --limit 10")
    emit(render_transactions(app.transactions.latest(args.limit)))
    return EXIT_OK


def cmd_search(app: App, args: argparse.Namespace) -> int:
    """조건에 맞는 거래를 최신순으로 출력한다."""
    if args.limit < 1:
        raise ValidationError("--limit 은 1 이상이어야 합니다.", "예: --limit 10")

    conditions = SearchFilter(
        date_from=parse_date(args.date_from) if args.date_from else None,
        date_to=parse_date(args.date_to) if args.date_to else None,
        category=args.category,
        type=parse_type(args.type) if args.type else None,
        keyword=args.keyword,
        tag=args.tag,
    )
    if conditions.date_from and conditions.date_to and conditions.date_from > conditions.date_to:
        raise ValidationError(
            "--from 이 --to 보다 뒤입니다.",
            f"--from {conditions.date_to} --to {conditions.date_from} 처럼 순서를 바꿔 보세요.",
        )
    if conditions.is_empty():
        print("[안내] 조건을 주지 않아 전체에서 최신순으로 보여줍니다.")

    emit(render_transactions(app.transactions.search(conditions, args.limit)))
    return EXIT_OK


def cmd_summary(app: App, args: argparse.Namespace) -> int:
    """월별 요약과 예산 사용률을 출력한다."""
    summary = app.budget_service.summarize(parse_month(args.month), top_n=args.top)
    emit(render_summary(summary))
    return EXIT_OK


def cmd_update(app: App, args: argparse.Namespace) -> int:
    """거래 수정. 옵션으로 준 필드만 바꾼다 (옵션 기반 방식으로 고정).

    대화형 대신 옵션 기반을 택한 이유는 README 에 적어 두었다.
    한 줄로 끝나고, 어떤 값이 무엇으로 바뀌었는지 명령 자체에 남는다.
    """
    before = app.repo.get(args.id)
    after = app.transactions.update(
        args.id,
        date=args.date,
        type=args.type,
        category=args.category,
        amount=args.amount,
        memo=args.memo,
        tags=args.tags,
    )
    print(f"[수정 완료] id={after.id}")
    print(f"  변경 전: {format_transaction(before)}")
    print(f"  변경 후: {format_transaction(after)}")
    return EXIT_OK


def cmd_delete(app: App, args: argparse.Namespace) -> int:
    """거래 삭제. 지우기 전 내용을 한 번 보여준다."""
    target = app.repo.get(args.id)
    app.transactions.delete(args.id)
    print(f"[삭제 완료] id={target.id}")
    print(f"  삭제한 내역: {format_transaction(target)}")
    return EXIT_OK


def cmd_budget(app: App, args: argparse.Namespace) -> int:
    """예산 설정(set)과 조회(list)."""
    if args.action == "list":
        emit(render_budgets(app.budgets.list()))
        return EXIT_OK

    # set
    if not args.month or not args.amount:
        raise ValidationError(
            "budget set 에는 --month 와 --amount 가 모두 필요합니다.",
            "예: budget set --month 2024-01 --amount 500000",
        )
    month = parse_month(args.month)
    amount = app.budget_service.set_budget(month, args.amount)
    print(f"[저장 완료] {month} 예산 {format_won(amount)}")
    print(f"[안내] summary --month {month} 로 사용률을 확인할 수 있습니다.")
    return EXIT_OK


def cmd_category(app: App, args: argparse.Namespace) -> int:
    """카테고리 추가/조회/삭제. 추가와 삭제는 대화형으로 이름을 받는다."""
    if args.action == "list":
        emit(render_categories(app.category_service.list()))
        return EXIT_OK

    if args.action == "add":
        name = ask("카테고리명: ", str.strip)
        saved = app.category_service.add(name)
        print(f"[저장 완료] category={saved}")
        return EXIT_OK

    # remove - 쓰고 있는 거래가 있으면 옮길 곳을 묻는다
    emit(render_categories(app.category_service.list()))
    name = ask("삭제할 카테고리명: ", str.strip)
    used = app.repo.count_in_category(name)

    replace_with: str | None = None
    if used:
        print(f"[안내] '{name}' 을(를) 쓰는 거래가 {used}건 있습니다.")
        print("[안내] 옮길 카테고리를 입력하면 그쪽으로 바꾼 뒤 삭제합니다.")
        replace_with = ask(
            "옮길 카테고리(엔터를 누르면 삭제 취소): ", str.strip, allow_empty=True, default=""
        )
        if not replace_with:
            print("[취소] 삭제하지 않았습니다.")
            return EXIT_OK

    moved = app.category_service.remove(name, replace_with=replace_with)
    print(f"[삭제 완료] category={name}")
    if moved:
        print(f"[안내] 거래 {moved}건을 '{replace_with}' 로 옮겼습니다.")
    return EXIT_OK


def month_range(month: str) -> tuple[str, str]:
    """'2024-02' -> ('2024-02-01', '2024-02-29'). 말일은 달마다 다르니 계산한다."""
    year, mon = int(month[:4]), int(month[5:7])
    last_day = calendar.monthrange(year, mon)[1]
    return f"{month}-01", f"{month}-{last_day:02d}"


def cmd_export(app: App, args: argparse.Namespace) -> int:
    """조건에 맞는 거래를 CSV 로 내보낸다. 조건은 하나 이상 필수."""
    if args.month:
        date_from, date_to = month_range(parse_month(args.month))
    elif args.date_from or args.date_to:
        # 한쪽만 줘도 되게 비어 있는 쪽은 열어 둔다
        date_from = parse_date(args.date_from) if args.date_from else None
        date_to = parse_date(args.date_to) if args.date_to else None
    else:
        raise ValidationError(
            "export 에는 기간 조건이 하나 이상 필요합니다.",
            "예: export --out export.csv --month 2024-01 "
            "또는 export --out export.csv --from 2024-01-01 --to 2024-01-31",
        )

    conditions = SearchFilter(
        date_from=date_from,
        date_to=date_to,
        category=args.category,
        type=parse_type(args.type) if args.type else None,
    )
    out = Path(args.out)
    count = app.csv_service.export_csv(out, conditions)
    print(f"[완료] {out} ({count} records)")
    if count == 0:
        print("[안내] 조건에 맞는 거래가 없어 헤더만 저장했습니다.")
    return EXIT_OK


def cmd_import(app: App, args: argparse.Namespace) -> int:
    """CSV 를 읽어 거래를 일괄 등록한다."""
    report = app.csv_service.import_csv(Path(args.source))
    print(f"[완료] imported={report.imported}, skipped={report.skipped}")
    for reason in report.reasons:
        print(f"  - 건너뜀 {reason}")
    if report.skipped > len(report.reasons):
        print(f"  - 그 밖에 {report.skipped - len(report.reasons)}건 더 건너뜀")
    if report.skipped and not report.imported:
        print("[힌트] 카테고리가 등록돼 있는지, 날짜·금액 형식이 맞는지 확인하세요.")
    return EXIT_OK


def cmd_backup(app: App, args: argparse.Namespace) -> int:
    """저장 파일을 타임스탬프 폴더로 복사해 둔다."""
    target, names = backup_data_dir(app.data_dir)
    print(f"[완료] 백업 {len(names)}개 파일 -> {target}")
    for name in names:
        print(f"  - {name}")
    print(f"[안내] 되돌리려면 restore --at {target.name}")
    return EXIT_OK


def cmd_restore(app: App, args: argparse.Namespace) -> int:
    """백업을 저장 폴더로 되돌린다. --list 면 목록만 보여준다."""
    if args.list_only:
        backups = list_backups(app.data_dir)
        if not backups:
            print("[안내] 백업이 없습니다.")
            print("[힌트] backup 명령으로 먼저 만드세요.")
            return EXIT_OK
        print(f"저장된 백업 {len(backups)}개 (오래된 것부터)")
        for stamp, count in backups:
            print(f"  {stamp}  파일 {count}개")
        print(f"[안내] 되돌리려면 restore --at {backups[-1][0]}")
        return EXIT_OK

    stamp, restored, safety = restore_data_dir(app.data_dir, args.at)
    print(f"[완료] {stamp} 시점으로 되돌렸습니다 ({len(restored)}개 파일)")
    for name in restored:
        print(f"  - {name}")
    print(f"[안내] 되돌리기 직전 상태는 {safety.name} 으로 백업해 두었습니다.")
    print(f"[안내] 이 복원을 취소하려면 restore --at {safety.name}")
    return EXIT_OK


def cmd_recurring(app: App, args: argparse.Namespace) -> int:
    """반복 내역 규칙 등록/조회/삭제와 특정 달 적용."""
    service = app.recurring_service

    if args.action == "list":
        emit(render_rules(service.list()))
        return EXIT_OK

    if args.action == "add":
        print(f"[안내] 등록된 카테고리: {', '.join(app.categories.list())}")
        day = ask("매달 며칠(1~28): ", parse_day)
        rule_type = ask("타입(income/expense): ", parse_type)
        category = ask("카테고리: ", app.transactions._require_category)
        amount = ask("금액(양수): ", parse_amount)
        memo = ask("메모(선택): ", str.strip, allow_empty=True)
        tags = ask("태그(쉼표로 구분, 없으면 엔터): ", parse_tags, allow_empty=True, default=[])
        rule = service.add(
            day=day, type=rule_type, category=category, amount=amount, memo=memo, tags=tags
        )
        print(f"[저장 완료] id={rule.id} (매달 {rule.day}일)")
        print("[안내] recurring apply --month YYYY-MM 로 그 달에 반영합니다.")
        return EXIT_OK

    if args.action == "remove":
        emit(render_rules(service.list()))
        rule_id = ask("삭제할 규칙 id: ", str.strip)
        service.remove(rule_id)
        print(f"[삭제 완료] id={rule_id}")
        return EXIT_OK

    # apply
    if not args.month:
        raise ValidationError(
            "recurring apply 에는 --month 가 필요합니다.",
            "예: recurring apply --month 2024-03",
        )
    report = service.apply(parse_month(args.month))
    print(f"[완료] created={len(report.created)}, skipped={len(report.skipped)}")
    for tx in report.created:
        print(f"  + {format_transaction(tx)}")
    for reason in report.skipped:
        print(f"  - 건너뜀 {reason}")
    if not report.created and not report.skipped:
        print("[안내] 등록된 반복 내역이 없습니다.")
    return EXIT_OK


# ------------------------------------------------------------- 명령어 정의


def build_parser() -> argparse.ArgumentParser:
    """명령어와 옵션을 정의한다. --help 출력은 argparse 가 만들어 준다."""
    parser = argparse.ArgumentParser(
        prog="python -m budget_app",
        description="콘솔 용돈 기입장 - 수입/지출을 기록하고 월별로 요약합니다.",
    )
    parser.add_argument(
        "--data-dir",
        default=str(DEFAULT_DATA_DIR),
        metavar="경로",
        help="저장 폴더 (기본: ./data)",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="실행 로그를 자세히 출력합니다"
    )

    sub = parser.add_subparsers(dest="command", metavar="명령", required=True)

    p_add = sub.add_parser("add", help="거래 추가 (대화형)")
    p_add.set_defaults(handler=cmd_add)

    p_list = sub.add_parser("list", help="거래 목록 조회 (최신순)")
    p_list.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIST_LIMIT,
        metavar="N",
        help=f"출력할 건수 (기본: {DEFAULT_LIST_LIMIT})",
    )
    p_list.set_defaults(handler=cmd_list)

    p_search = sub.add_parser("search", help="조건으로 거래 검색")
    p_search.add_argument("--from", dest="date_from", metavar="YYYY-MM-DD", help="시작 날짜(포함)")
    p_search.add_argument("--to", dest="date_to", metavar="YYYY-MM-DD", help="끝 날짜(포함)")
    p_search.add_argument("--category", metavar="이름", help="카테고리")
    p_search.add_argument("--type", choices=("income", "expense"), help="income 또는 expense")
    p_search.add_argument("--q", dest="keyword", metavar="키워드", help="메모에 포함된 말")
    p_search.add_argument("--tag", metavar="태그", help="태그 하나")
    p_search.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_SEARCH_LIMIT,
        metavar="N",
        help=f"출력할 건수 (기본: {DEFAULT_SEARCH_LIMIT})",
    )
    p_search.set_defaults(handler=cmd_search)

    p_summary = sub.add_parser("summary", help="월별 요약 (예산 사용률 포함)")
    p_summary.add_argument("--month", required=True, metavar="YYYY-MM", help="요약할 달")
    p_summary.add_argument(
        "--top", type=int, default=DEFAULT_TOP_N, metavar="N",
        help=f"지출 상위 카테고리 개수 (기본: {DEFAULT_TOP_N})",
    )
    p_summary.set_defaults(handler=cmd_summary)

    p_update = sub.add_parser("update", help="거래 수정 (옵션 기반)")
    p_update.add_argument("--id", required=True, metavar="TX-000001", help="수정할 거래 id")
    p_update.add_argument("--date", metavar="YYYY-MM-DD", help="바꿀 날짜")
    p_update.add_argument("--type", choices=("income", "expense"), help="바꿀 타입")
    p_update.add_argument("--category", metavar="이름", help="바꿀 카테고리")
    p_update.add_argument("--amount", metavar="금액", help="바꿀 금액 (양수)")
    p_update.add_argument("--memo", metavar="문자열", help="바꿀 메모")
    p_update.add_argument("--tags", metavar="a,b", help="바꿀 태그 (쉼표 구분, 빈 값이면 비움)")
    p_update.set_defaults(handler=cmd_update)

    p_delete = sub.add_parser("delete", help="거래 삭제")
    p_delete.add_argument("--id", required=True, metavar="TX-000001", help="삭제할 거래 id")
    p_delete.set_defaults(handler=cmd_delete)

    p_budget = sub.add_parser("budget", help="월 예산 설정/조회")
    p_budget.add_argument("action", choices=("set", "list"), help="set=설정, list=조회")
    p_budget.add_argument("--month", metavar="YYYY-MM", help="예산을 설정할 달 (set 에 필요)")
    p_budget.add_argument("--amount", metavar="금액", help="예산 금액 (set 에 필요, 양수)")
    p_budget.set_defaults(handler=cmd_budget)

    p_category = sub.add_parser("category", help="카테고리 추가/조회/삭제")
    p_category.add_argument(
        "action", choices=("add", "list", "remove"), help="add·remove 는 대화형으로 이름을 묻습니다"
    )
    p_category.set_defaults(handler=cmd_category)

    p_export = sub.add_parser("export", help="조건에 맞는 거래를 CSV 로 내보내기")
    p_export.add_argument("--out", required=True, metavar="파일", help="저장할 CSV 경로")
    p_export.add_argument("--month", metavar="YYYY-MM", help="그 달 전체를 대상으로")
    p_export.add_argument("--from", dest="date_from", metavar="YYYY-MM-DD", help="시작 날짜(포함)")
    p_export.add_argument("--to", dest="date_to", metavar="YYYY-MM-DD", help="끝 날짜(포함)")
    p_export.add_argument("--category", metavar="이름", help="카테고리로 더 좁히기")
    p_export.add_argument("--type", choices=("income", "expense"), help="타입으로 더 좁히기")
    p_export.set_defaults(handler=cmd_export)

    p_import = sub.add_parser("import", help="CSV 에서 거래 일괄 등록")
    p_import.add_argument(
        "--from", dest="source", required=True, metavar="파일", help="읽어들일 CSV 경로"
    )
    p_import.set_defaults(handler=cmd_import)

    p_backup = sub.add_parser("backup", help="저장 파일을 타임스탬프 폴더로 백업")
    p_backup.set_defaults(handler=cmd_backup)

    p_restore = sub.add_parser("restore", help="백업을 되돌리기")
    p_restore.add_argument(
        "--at", metavar="YYYYMMDD-HHMMSS", help="되돌릴 시점 (생략하면 가장 최근 백업)"
    )
    p_restore.add_argument(
        "--list", dest="list_only", action="store_true", help="저장된 백업 목록만 보기"
    )
    p_restore.set_defaults(handler=cmd_restore)

    p_recurring = sub.add_parser("recurring", help="반복 내역(월급·월세) 등록과 적용")
    p_recurring.add_argument(
        "action",
        choices=("add", "list", "remove", "apply"),
        help="add·remove 는 대화형, apply 는 --month 와 함께",
    )
    p_recurring.add_argument("--month", metavar="YYYY-MM", help="apply 할 달")
    p_recurring.set_defaults(handler=cmd_recurring)

    return parser


@handle_errors
def run(args: argparse.Namespace) -> int:
    """명령 하나를 실행한다. 오류는 데코레이터가 받아 종료 코드로 바꾼다."""
    app = build_app(Path(args.data_dir))
    handler: Callable[[App, argparse.Namespace], int] = args.handler
    return handler(app, args)


def main(argv: list[str] | None = None) -> int:
    """진입점. 돌려주는 값이 그대로 프로세스 종료 코드가 된다."""
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose)
    return run(args)
