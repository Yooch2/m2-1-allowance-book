"""파일 입출력 계층.

저장 포맷은 JSONL(JSON Lines) 하나로 고정했다. 한 줄이 곧 레코드 하나라서
- 추가는 파일 끝에 한 줄 붙이면 끝이고,
- 읽기는 한 줄씩 끊어 처리할 수 있어 전체를 메모리에 올릴 필요가 없다.
tags 처럼 목록인 값이나 쉼표가 섞인 메모도 그대로 담긴다.

파일은 용도별로 나눈다.
    data/transactions.jsonl  거래 내역
    data/categories.jsonl    카테고리 목록
    data/budgets.jsonl       월 예산
    data/recurring.jsonl     반복 내역 규칙
"""

from __future__ import annotations

import functools
import json
import os
import shutil
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import IO, Any

from .decorators import log, log_call, timed
from .errors import AppError, NotFoundError, ValidationError
from .models import Budget, RecurringRule, Transaction

DEFAULT_DATA_DIR = Path("./data")
DEFAULT_CATEGORIES: tuple[str, ...] = ("food", "transport", "rent", "etc")
LOCK_FILENAME = ".lock"

try:
    import fcntl  # Unix 계열에만 있다 (macOS, Linux)
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt  # Windows 에만 있다
except ImportError:  # pragma: no cover - Unix 계열
    msvcrt = None  # type: ignore[assignment]

# msvcrt.locking 은 LK_LOCK 으로 1초씩 10번 기다린 뒤 OSError 를 낸다.
# flock 처럼 "풀릴 때까지" 기다리게 하려면 다시 걸어야 해서, 상한을 둔다.
LOCK_WAIT_SECONDS = 120


# ------------------------------------------------------------- 동시 실행 보호


@contextmanager
def data_lock(data_dir: Path) -> Iterator[None]:
    """저장 폴더에 쓰는 동안 다른 프로세스를 기다리게 한다.

    왜 필요한가. 수정·삭제는 파일을 통째로 다시 쓰는데, '다 읽고 교체하기 직전'의
    짧은 틈에 다른 프로세스가 한 줄을 덧붙이면 그 줄은 새 파일에 없다. 교체되는
    순간 사라진다. os.replace 가 원자적인 건 '반쯤 쓰인 파일이 안 남는다'는 뜻이지,
    '그 사이에 끼어든 변경을 지켜 준다'는 뜻이 아니다.

    그래서 쓰기 작업 전체를 락으로 줄 세운다. flock 은 프로세스가 죽으면 OS 가
    알아서 풀어 주기 때문에, 락 파일만 남고 아무도 못 쓰게 되는 일이 없다.
    읽기는 락을 잡지 않는다 - 교체가 원자적이라 읽는 쪽은 '옛 파일' 아니면
    '새 파일' 하나를 보게 된다.
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    lock_path = data_dir / LOCK_FILENAME

    if fcntl is None and msvcrt is None:  # pragma: no cover - 둘 다 없는 환경
        log.warning("이 환경에서는 파일 락을 쓸 수 없습니다. 한 번에 하나씩 실행하세요.")
        yield
        return

    with lock_path.open("w") as fp:
        _acquire(fp)
        try:
            yield
        finally:
            _release(fp)


def _acquire(fp: IO[str]) -> None:
    """플랫폼에 맞는 방법으로 배타 락을 잡는다. 풀릴 때까지 기다린다."""
    if fcntl is not None:
        fcntl.flock(fp.fileno(), fcntl.LOCK_EX)  # 먼저 잡은 쪽이 끝날 때까지 기다린다
        return

    # Windows: 바이트 1개에 배타 락을 건다. LK_LOCK 이 10초 만에 포기하므로
    # 상한까지 다시 건다. 끝내 못 잡으면 조용히 넘기지 않고 알린다.
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            msvcrt.locking(fp.fileno(), msvcrt.LK_LOCK, 1)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise AppError(
                    f"다른 프로세스가 저장 폴더를 {LOCK_WAIT_SECONDS}초 넘게 쓰고 있습니다.",
                    "실행 중인 다른 창을 닫고 다시 시도하세요.",
                ) from None


def _release(fp: IO[str]) -> None:
    """잡았던 락을 푼다."""
    if fcntl is not None:
        fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
        return
    fp.seek(0)
    msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)


def with_data_lock(func: Callable[..., Any]) -> Callable[..., Any]:
    """저장 폴더 락을 잡고 실행한다. self.data_dir 을 가진 메서드에 붙인다.

    락을 잡는 건 겉으로 드러난 쓰기 메서드뿐이다. 그 안에서 부르는
    append_jsonl / write_jsonl_atomic 에는 붙이지 않는다 - 같은 프로세스가
    락을 두 번 잡으려 들면 자기 자신을 기다리다 멈춘다.
    """

    @functools.wraps(func)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        with data_lock(self.data_dir):
            return func(self, *args, **kwargs)

    return wrapper



# ------------------------------------------------------------- JSONL 입출력


def iter_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    """파일을 앞에서부터 한 줄씩 읽어 dict 로 넘긴다 (제너레이터).

    return 이 아니라 yield 라서, 호출한 쪽이 한 건을 다 쓸 때까지
    다음 줄은 읽지도 않는다. 10만 건짜리 파일이어도 메모리에는 한 줄만 올라간다.
    파일이 아직 없으면 아무것도 내놓지 않는다.
    """
    if not path.exists():
        return
    with path.open("r", encoding="utf-8") as fp:
        for line_no, line in enumerate(fp, 1):
            text = line.strip()
            if not text:
                continue
            try:
                yield json.loads(text)
            except json.JSONDecodeError:
                # 한 줄이 깨져도 나머지는 살린다. JSONL 을 고른 이유 중 하나다.
                log.warning("%s %d번째 줄을 건너뜁니다 (JSON 형식 오류)", path.name, line_no)


def iter_jsonl_reverse(path: Path, block_size: int = 8192) -> Iterator[dict[str, Any]]:
    """파일을 뒤에서부터 한 줄씩 읽어 dict 로 넘긴다 (제너레이터).

    '최신순'은 가장 최근에 추가된 줄이 맨 아래에 있다는 뜻이므로,
    정렬하려고 전체를 읽어 올리는 대신 파일 끝에서부터 거슬러 올라간다.
    덕분에 `list --limit 3` 은 마지막 블록 하나만 읽고 끝난다.

    블록 경계에 걸쳐 잘린 앞쪽 조각(tail)은 다음 블록과 이어 붙인 뒤에야
    해석하므로, UTF-8 한글이 중간에서 쪼개질 일이 없다.
    """
    if not path.exists():
        return
    with path.open("rb") as fp:
        fp.seek(0, os.SEEK_END)
        remaining = fp.tell()
        tail = b""
        while remaining > 0:
            size = min(block_size, remaining)
            remaining -= size
            fp.seek(remaining)
            chunk = fp.read(size) + tail
            parts = chunk.split(b"\n")
            tail = parts.pop(0)  # 아직 앞쪽이 안 읽혀서 완성되지 않은 조각
            for raw in reversed(parts):
                record = _decode_line(raw, path)
                if record is not None:
                    yield record
        record = _decode_line(tail, path)
        if record is not None:
            yield record


def _decode_line(raw: bytes, path: Path) -> dict[str, Any] | None:
    """바이트 한 줄을 dict 로. 빈 줄이나 깨진 줄은 None."""
    text = raw.strip()
    if not text:
        return None
    try:
        return json.loads(text.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        log.warning("%s 에서 읽을 수 없는 줄을 건너뜁니다", path.name)
        return None


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    """파일 끝에 한 줄 덧붙인다. 기존 내용은 건드리지 않는다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(record, ensure_ascii=False) + "\n")


@timed
def write_jsonl_atomic(path: Path, records: Iterable[dict[str, Any]]) -> int:
    """전체를 다시 쓰되, 임시 파일에 먼저 쓰고 rename 으로 갈아 끼운다.

    원본에 직접 덮어쓰는 도중 프로그램이 죽으면 파일이 반만 남는다.
    임시 파일에 다 쓴 뒤 os.replace 로 교체하면, 같은 파일 시스템 안에서는
    이 교체가 원자적이라 어느 시점에 죽든 '예전 파일' 아니면 '새 파일'만 남는다.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    count = 0
    try:
        with tmp.open("w", encoding="utf-8") as fp:
            for record in records:
                fp.write(json.dumps(record, ensure_ascii=False) + "\n")
                count += 1
            fp.flush()
            os.fsync(fp.fileno())  # 디스크까지 내려간 걸 확인하고 교체한다
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return count


# ------------------------------------------------------------- 카테고리


class CategoryStore:
    """카테고리 목록 저장소. data/categories.jsonl 담당."""

    FILENAME = "categories.jsonl"

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.path = data_dir / self.FILENAME

    def ensure_initialized(self) -> bool:
        """파일이 없으면 기본 카테고리로 만들어 둔다.

        미션의 (안 A) 쪽을 골랐다. 처음 쓰는 사람이 add 부터 막히지 않도록
        food / transport / rent / etc 를 깔아 준다.
        새로 만들었으면 True 를 돌려줘서 CLI 가 안내 문구를 띄우게 한다.
        """
        if self.path.exists():
            return False
        write_jsonl_atomic(self.path, ({"name": name} for name in DEFAULT_CATEGORIES))
        return True

    def list(self) -> list[str]:
        """등록된 카테고리 이름을 저장 순서대로."""
        return [str(row["name"]) for row in iter_jsonl(self.path) if "name" in row]

    def exists(self, name: str) -> bool:
        return name in self.list()

    @with_data_lock
    def add(self, name: str) -> str:
        """새 카테고리 등록. 이미 있으면 오류."""
        clean = self._validate(name)
        if self.exists(clean):
            raise ValidationError(
                f"'{clean}' 카테고리는 이미 있습니다.",
                "category list 로 등록된 목록을 확인하세요.",
            )
        append_jsonl(self.path, {"name": clean})
        return clean

    @with_data_lock
    def remove(self, name: str) -> None:
        """카테고리 삭제. 사용 중인지 검사하는 건 서비스 계층 몫이다."""
        names = self.list()
        if name not in names:
            raise AppError(
                f"'{name}' 카테고리가 없습니다.", "category list 로 목록을 확인하세요."
            )
        write_jsonl_atomic(self.path, ({"name": n} for n in names if n != name))

    @staticmethod
    def _validate(name: str) -> str:
        clean = name.strip()
        if not clean:
            raise ValidationError("카테고리명이 비어 있습니다.", "예: food")
        if len(clean) > 30:
            raise ValidationError("카테고리명은 30자까지 가능합니다.", f"입력 길이: {len(clean)}자")
        return clean


# ------------------------------------------------------------- 거래 내역

ID_PREFIX = "TX-"
ID_WIDTH = 6


def format_tx_id(number: int) -> str:
    """12 -> 'TX-000012'."""
    return f"{ID_PREFIX}{number:0{ID_WIDTH}d}"


def parse_tx_id_number(tx_id: str) -> int:
    """'TX-000012' -> 12. 규칙에 안 맞으면 0."""
    if not tx_id.startswith(ID_PREFIX):
        return 0
    try:
        return int(tx_id[len(ID_PREFIX) :])
    except ValueError:
        return 0


class TransactionRepository:
    """거래 내역 저장소. data/transactions.jsonl 담당.

    추가는 파일 끝에 덧붙이기만 하므로, 파일 순서가 곧 등록 순서다.
    그래서 '최신순'은 정렬이 아니라 역순 읽기로 얻는다.
    """

    FILENAME = "transactions.jsonl"

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.path = data_dir / self.FILENAME

    def ensure_initialized(self) -> bool:
        """저장 파일이 없으면 빈 파일로 만들어 둔다."""
        if self.path.exists():
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch()
        return True

    def next_id(self) -> str:
        """다음 거래 id.

        마지막 줄 하나만 읽으면 되므로, 파일이 아무리 커도 비용이 같다.
        """
        for row in iter_jsonl_reverse(self.path):
            number = parse_tx_id_number(str(row.get("id", "")))
            if number:
                return format_tx_id(number + 1)
        return format_tx_id(1)

    @with_data_lock
    @log_call
    def add(self, tx: Transaction) -> Transaction:
        """거래 한 건 추가. 파일 끝에 한 줄 덧붙인다.

        id 는 바깥에서 받지 않고 **락을 잡은 뒤 여기서** 매긴다.
        '번호를 읽고 → 그 번호로 쓴다' 사이에 다른 프로세스가 끼어들면
        같은 id 가 두 번 나오기 때문이다. 두 동작을 한 락 안에 묶어야 한다.
        """
        tx.id = self.next_id()
        append_jsonl(self.path, tx.to_dict())
        return tx

    @with_data_lock
    @timed
    @log_call
    def add_many(self, transactions: Iterable[Transaction]) -> int:
        """여러 건을 한 번에 추가한다 (import 용).

        id 는 여기서 이어서 매긴다. 건마다 next_id() 를 부르면
        그때마다 파일을 다시 열게 되므로 번호만 1씩 올려 쓴다.
        """
        number = parse_tx_id_number(self.next_id())
        count = 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fp:
            for tx in transactions:
                tx.id = format_tx_id(number)
                fp.write(json.dumps(tx.to_dict(), ensure_ascii=False) + "\n")
                number += 1
                count += 1
        return count

    def iter_latest(self) -> Iterator[Transaction]:
        """최신순(= 최근 등록순)으로 거래를 하나씩 넘긴다."""
        for row in iter_jsonl_reverse(self.path):
            yield Transaction.from_dict(row)

    def iter_all(self) -> Iterator[Transaction]:
        """등록된 순서대로 거래를 하나씩 넘긴다 (요약 집계용)."""
        for row in iter_jsonl(self.path):
            yield Transaction.from_dict(row)

    def get(self, tx_id: str) -> Transaction:
        """id 로 한 건 찾기. 없으면 NotFoundError."""
        for tx in self.iter_latest():
            if tx.id == tx_id:
                return tx
        raise NotFoundError(
            f"없는 데이터입니다: id={tx_id}",
            "list 명령으로 존재하는 id 를 먼저 확인하세요.",
        )

    def count_in_category(self, category: str) -> int:
        """해당 카테고리를 쓰는 거래 건수 (카테고리 삭제 전 확인용)."""
        return sum(1 for tx in self.iter_all() if tx.category == category)

    @with_data_lock
    @timed
    @log_call
    def rename_category(self, old: str, new: str) -> int:
        """거래들의 카테고리 이름을 한꺼번에 바꾸고 바뀐 건수를 돌려준다.

        카테고리를 지우면서 쓰던 내역을 다른 카테고리로 옮길 때 쓴다.
        여기서도 읽으면서 임시 파일로 흘려보내고 마지막에 원자적으로 교체한다.
        """
        changed = 0

        def rewritten() -> Iterator[dict[str, Any]]:
            nonlocal changed
            for row in iter_jsonl(self.path):
                if row.get("category") == old:
                    row["category"] = new
                    changed += 1
                yield row

        write_jsonl_atomic(self.path, rewritten())
        return changed

    @with_data_lock
    @timed
    @log_call
    def replace(self, tx_id: str, updated: Transaction) -> None:
        """id 가 같은 줄을 새 내용으로 갈아 끼운다.

        JSONL 은 줄 길이가 제각각이라 '그 줄만' 고쳐 쓸 수 없다.
        그래서 전체를 다시 쓰는데, 읽으면서 바로 임시 파일로 흘려보내므로
        메모리에 올라오는 건 여전히 한 줄뿐이다.
        교체는 write_jsonl_atomic 안의 os.replace 가 맡는다.
        """
        if not self._exists(tx_id):
            raise NotFoundError(
                f"없는 데이터입니다: id={tx_id}",
                "list 명령으로 존재하는 id 를 먼저 확인하세요.",
            )
        write_jsonl_atomic(
            self.path,
            (
                updated.to_dict() if str(row.get("id")) == tx_id else row
                for row in iter_jsonl(self.path)
            ),
        )

    @with_data_lock
    @timed
    @log_call
    def delete(self, tx_id: str) -> None:
        """id 가 같은 줄을 빼고 전부 다시 쓴다."""
        if not self._exists(tx_id):
            raise NotFoundError(
                f"없는 데이터입니다: id={tx_id}",
                "list 명령으로 존재하는 id 를 먼저 확인하세요.",
            )
        write_jsonl_atomic(
            self.path,
            (row for row in iter_jsonl(self.path) if str(row.get("id")) != tx_id),
        )

    def _exists(self, tx_id: str) -> bool:
        """재작성 전에 대상이 있는지 먼저 본다.

        없는 id 로 파일을 통째로 다시 쓰는 헛수고를 막는다.
        """
        return any(str(row.get("id")) == tx_id for row in iter_jsonl_reverse(self.path))


# ------------------------------------------------------------- 예산


class BudgetStore:
    """월 예산 저장소. data/budgets.jsonl 담당."""

    FILENAME = "budgets.jsonl"

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.path = data_dir / self.FILENAME

    def ensure_initialized(self) -> bool:
        if self.path.exists():
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch()
        return True

    @with_data_lock
    @log_call
    def set(self, month: str, amount: int) -> None:
        """그 달 예산을 저장한다. 이미 있으면 새 금액으로 바꾼다.

        한 달에 예산은 하나뿐이어야 하므로 덧붙이기가 아니라 전체 재작성이다.
        """
        budgets = {b.month: b.amount for b in self.list()}
        budgets[month] = amount
        write_jsonl_atomic(
            self.path,
            (
                Budget(month=m, amount=a).to_dict()
                for m, a in sorted(budgets.items())
            ),
        )

    def get(self, month: str) -> Budget | None:
        """그 달 예산. 설정한 적 없으면 None."""
        for budget in self.list():
            if budget.month == month:
                return budget
        return None

    def list(self) -> list[Budget]:
        """저장된 예산 전부. 보통 열두어 줄이라 목록으로 받아도 부담이 없다."""
        return [Budget.from_dict(row) for row in iter_jsonl(self.path) if "month" in row]


# ------------------------------------------------------------- 백업


BACKUP_DIRNAME = "backups"


def backup_stamp() -> str:
    """백업 이름에 쓰는 타임스탬프. 20261215-213116 꼴."""
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def unique_stamp(data_dir: Path) -> str:
    """아직 안 쓴 백업 이름을 고른다.

    초 단위라 같은 초에 두 번 백업하면 이름이 겹친다. 겹친 채로
    exist_ok=True 로 덮어쓰면 **되돌릴 백업이 그 자리에서 사라진다.**
    (restore 가 되돌리기 직전 상태를 백업할 때 실제로 그렇게 됐다.)
    그래서 이미 있으면 -2, -3 을 붙인다.
    """
    base = backup_stamp()
    backups = data_dir / BACKUP_DIRNAME
    if not (backups / base).exists():
        return base
    serial = 2
    while (backups / f"{base}-{serial}").exists():
        serial += 1
    return f"{base}-{serial}"


def strip_stamp(filename: str, stamp: str) -> str:
    """transactions-20261215-213116.jsonl -> transactions.jsonl (복원용)."""
    return filename.replace(f"-{stamp}", "", 1)


@timed
@log_call
def backup_data_dir(data_dir: Path) -> tuple[Path, list[str]]:
    """저장 파일을 타임스탬프 폴더로 복사하고 (폴더, 파일목록)을 돌려준다.

    update/delete 는 파일을 통째로 다시 쓰기 때문에, 잘못 지운 걸 되돌리려면
    그 전 상태가 어딘가 남아 있어야 한다. 그래서 운영 안전장치로 백업을 둔다.
    copy2 를 쓰면 수정 시각까지 따라와서 언제 적 데이터인지 알아보기 쉽다.

    타임스탬프는 **폴더 이름과 파일 이름 양쪽에** 넣는다.
        data/backups/20261215-213116/transactions-20261215-213116.jsonl
    폴더에만 넣으면 파일을 다른 데로 옮겼을 때 언제 적 백업인지 알 수 없고,
    파일에만 넣으면 한 시점의 파일 네 개가 흩어진다. 둘 다 넣으면 폴더째
    되돌리기도 쉽고, 파일 하나만 떼어 놔도 날짜가 따라다닌다.

    쓰기 중에 복사하면 파일마다 시점이 어긋날 수 있어 락을 잡고 복사한다.
    """
    with data_lock(data_dir):
        sources = sorted(p for p in data_dir.glob("*.jsonl") if p.is_file())
        if not sources:
            raise AppError(
                f"백업할 저장 파일이 없습니다: {data_dir}",
                "add 명령으로 거래를 먼저 등록하거나 --data-dir 경로를 확인하세요.",
            )

        stamp = unique_stamp(data_dir)
        target = data_dir / BACKUP_DIRNAME / stamp
        # exist_ok=False: 이미 있는 백업을 덮어쓰면 되돌릴 자리가 사라진다
        target.mkdir(parents=True)

        saved: list[str] = []
        for source in sources:
            name = f"{source.stem}-{stamp}{source.suffix}"
            shutil.copy2(source, target / name)
            saved.append(name)
        return target, saved


def list_backups(data_dir: Path) -> list[tuple[str, int]]:
    """백업 목록을 (타임스탬프, 파일 수)로. 오래된 것부터."""
    backups = data_dir / BACKUP_DIRNAME
    if not backups.is_dir():
        return []
    return [
        (folder.name, len(list(folder.glob("*.jsonl"))))
        for folder in sorted(folder for folder in backups.iterdir() if folder.is_dir())
    ]


@timed
@log_call
def restore_data_dir(data_dir: Path, stamp: str | None = None) -> tuple[str, list[str], Path]:
    """백업을 저장 폴더로 되돌린다. stamp 를 안 주면 가장 최근 백업.

    파일 이름에 붙은 타임스탬프를 떼면서 복사한다. 그래서 복원한 파일은
    프로그램이 바로 읽을 수 있는 이름(transactions.jsonl)이 된다.

    되돌리기 전에 **지금 상태를 먼저 백업한다.** 엉뚱한 시점으로 되돌렸을 때
    돌아올 자리가 없으면 안 되기 때문이다. 돌려주는 값의 세 번째가 그 백업 폴더다.
    """
    available = list_backups(data_dir)
    if not available:
        raise NotFoundError(
            f"되돌릴 백업이 없습니다: {data_dir / BACKUP_DIRNAME}",
            "backup 명령으로 먼저 백업을 만드세요.",
        )

    chosen = stamp or available[-1][0]
    if chosen not in {name for name, _ in available}:
        raise NotFoundError(
            f"그 시점의 백업이 없습니다: {chosen}",
            "restore --list 로 있는 백업을 확인하세요.",
        )

    # 되돌리기 전에 현재 상태를 남겨 둔다 (restore 자체를 되돌릴 수 있게)
    safety, _ = backup_data_dir(data_dir)

    source_dir = data_dir / BACKUP_DIRNAME / chosen
    with data_lock(data_dir):
        restored: list[str] = []
        for source in sorted(source_dir.glob("*.jsonl")):
            original = strip_stamp(source.name, chosen)
            shutil.copy2(source, data_dir / original)
            restored.append(original)
    return chosen, restored, safety


# ------------------------------------------------------------- 반복 내역


RULE_PREFIX = "RC-"
RULE_WIDTH = 3


def format_rule_id(number: int) -> str:
    """1 -> 'RC-001'."""
    return f"{RULE_PREFIX}{number:0{RULE_WIDTH}d}"


class RecurringStore:
    """반복 내역 규칙 저장소. data/recurring.jsonl 담당."""

    FILENAME = "recurring.jsonl"

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.path = data_dir / self.FILENAME

    def ensure_initialized(self) -> bool:
        if self.path.exists():
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch()
        return True

    def list(self) -> list[RecurringRule]:
        """등록된 규칙 전부. 보통 몇 줄이라 목록으로 받는다."""
        return [RecurringRule.from_dict(row) for row in iter_jsonl(self.path) if "day" in row]

    def next_id(self) -> str:
        """다음 규칙 id. 지웠다 다시 만들어도 번호가 겹치지 않게 최댓값+1 로 한다."""
        numbers = [
            int(rule.id[len(RULE_PREFIX) :])
            for rule in self.list()
            if rule.id.startswith(RULE_PREFIX) and rule.id[len(RULE_PREFIX) :].isdigit()
        ]
        return format_rule_id(max(numbers, default=0) + 1)

    @with_data_lock
    @log_call
    def add(self, rule: RecurringRule) -> RecurringRule:
        append_jsonl(self.path, rule.to_dict())
        return rule

    @with_data_lock
    @log_call
    def remove(self, rule_id: str) -> None:
        rules = self.list()
        if not any(r.id == rule_id for r in rules):
            raise NotFoundError(
                f"없는 규칙입니다: id={rule_id}", "recurring list 로 등록된 규칙을 확인하세요."
            )
        write_jsonl_atomic(self.path, (r.to_dict() for r in rules if r.id != rule_id))
