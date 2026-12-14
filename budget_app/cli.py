"""명령어 해석과 화면 입출력.

이 계층은 '무엇을 묻고 무엇을 보여줄지'만 안다. 금액이 양수인지, 카테고리가
등록돼 있는지 같은 판단은 services 가, 파일을 어떻게 읽고 쓰는지는 storage 가
한다. 그래서 여기 있는 함수는 대부분 '입력 받기 -> 서비스 호출 -> 출력' 세 줄이다.

입력 기본 방식은 대화형(input)이고, list/search/summary/export/import/delete/
update/budget/category 는 옵션 인자 방식이다. 옵션 표기는 모두 -- 로 통일했다.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .decorators import handle_errors, setup_logging
from .errors import EXIT_OK, AppError, ValidationError
from .formatting import render_transactions
from .models import parse_amount, parse_date, parse_tags, parse_type
from .services import CategoryService, TransactionService
from .storage import (
    DEFAULT_DATA_DIR,
    CategoryStore,
    TransactionRepository,
)

DEFAULT_LIST_LIMIT = 10


# ------------------------------------------------------------- 조립


@dataclass
class App:
    """저장소와 서비스를 한 번에 들고 다니는 묶음."""

    data_dir: Path
    repo: TransactionRepository
    categories: CategoryStore
    transactions: TransactionService
    category_service: CategoryService


def build_app(data_dir: Path) -> App:
    """저장 폴더를 열어 저장소와 서비스를 조립한다.

    저장 파일이 없으면 여기서 만든다. 카테고리는 비어 있으면 기본값
    (food, transport, rent, etc)을 깔아 주고 그 사실을 안내한다.
    """
    repo = TransactionRepository(data_dir)
    categories = CategoryStore(data_dir)

    created: list[str] = []
    if repo.ensure_initialized():
        created.append(repo.FILENAME)
    if categories.ensure_initialized():
        created.append(f"{categories.FILENAME} (기본 카테고리 생성)")
    if created:
        print(f"[안내] 저장 파일을 새로 만들었습니다: {', '.join(created)}")
        print(f"[안내] 저장 위치: {data_dir.resolve()}")

    transactions = TransactionService(repo, categories)
    return App(
        data_dir=data_dir,
        repo=repo,
        categories=categories,
        transactions=transactions,
        category_service=CategoryService(categories, repo),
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
