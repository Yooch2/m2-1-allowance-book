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

import json
import os
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from .decorators import log, timed
from .errors import AppError, ValidationError

DEFAULT_DATA_DIR = Path("./data")
DEFAULT_CATEGORIES: tuple[str, ...] = ("food", "transport", "rent", "etc")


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
