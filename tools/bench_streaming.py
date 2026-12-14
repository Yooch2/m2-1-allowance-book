"""제너레이터 스트리밍이 실제로 메모리를 얼마나 아끼는지 재 본다.

왜 넣었나: README 에 "메모리를 아낀다"고 적어 놓고 숫자가 없으면 그냥 주장이다.
직접 돌려서 확인할 수 있게 측정 스크립트를 남긴다. 표준 라이브러리만 쓴다.

    python tools/bench_streaming.py           # 10만 건으로 측정
    python tools/bench_streaming.py 500000    # 건수를 바꿔서

tracemalloc 으로 '최대 메모리'를, perf_counter 로 걸린 시간을 잰다.
테스트 파일은 ./bench_data 에 만들어지고, 지워도 된다.
"""

from __future__ import annotations

import itertools
import json
import sys
import time
import tracemalloc
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from budget_app.storage import TransactionRepository  # noqa: E402

CATEGORIES = ("food", "transport", "rent", "etc")


def make_file(path: Path, count: int) -> None:
    """측정용 거래 파일을 만든다. 이미 같은 줄 수면 다시 만들지 않는다."""
    if path.exists() and sum(1 for _ in path.open(encoding="utf-8")) == count:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fp:
        for i in range(1, count + 1):
            record = {
                "id": f"TX-{i:06d}",
                "date": f"2024-{(i % 12) + 1:02d}-{(i % 28) + 1:02d}",
                "type": "expense" if i % 3 else "income",
                "category": CATEGORIES[i % 4],
                "amount": (i % 900 + 100) * 10,
                "memo": f"내역 {i}번 메모",
                "tags": ["meal"] if i % 2 else [],
            }
            fp.write(json.dumps(record, ensure_ascii=False) + "\n")


def measure(label: str, func: Callable[[], Any]) -> tuple[int, float]:
    """최대 메모리(바이트)와 걸린 시간(ms)을 돌려준다."""
    tracemalloc.start()
    started = time.perf_counter()
    func()
    elapsed = (time.perf_counter() - started) * 1000
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print(f"  {label:36} 최대 메모리 {peak / 1024:9,.0f} KB   {elapsed:8.1f} ms")
    return peak, elapsed


def main(count: int = 100_000) -> int:
    data_dir = Path(__file__).resolve().parent.parent / "bench_data"
    path = data_dir / "transactions.jsonl"

    print(f"측정용 파일 만드는 중... ({count:,}건)")
    make_file(path, count)
    print(f"파일: {path.name}  {count:,}줄  {path.stat().st_size / 1024 / 1024:.1f} MB\n")

    repo = TransactionRepository(data_dir)

    print("[1] list --limit 3 — 최신 3건만 필요한 경우")
    streamed = measure(
        "제너레이터 역순 읽기 (이 프로그램)",
        lambda: [tx.id for tx in itertools.islice(repo.iter_latest(), 3)],
    )
    loaded = measure(
        "전체 readlines + sort (안 쓴 방식)",
        lambda: sorted(
            (json.loads(line) for line in path.open(encoding="utf-8")),
            key=lambda row: row["id"],
            reverse=True,
        )[:3],
    )
    print(f"  => 메모리 {loaded[0] / streamed[0]:,.0f}배, 시간 {loaded[1] / streamed[1]:,.0f}배 차이\n")

    print("[2] summary --month — 한 달치 합계")
    streamed2 = measure(
        "순방향 스트리밍 집계 (이 프로그램)",
        lambda: sum(tx.amount for tx in repo.iter_all() if tx.month == "2024-03"),
    )
    loaded2 = measure(
        "전체를 리스트로 올린 뒤 집계",
        lambda: sum(tx.amount for tx in list(repo.iter_all()) if tx.month == "2024-03"),
    )
    print(f"  => 메모리 {loaded2[0] / streamed2[0]:,.0f}배 차이\n")

    print(f"측정용 파일은 {data_dir} 에 있습니다. 지워도 됩니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 100_000))
