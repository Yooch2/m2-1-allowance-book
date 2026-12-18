"""budget_app 자체 점검.

외부 라이브러리 없이 표준 unittest 만 쓴다.

    python -m unittest discover -s tests -v
    python -m unittest tests.test_budget_app
"""

from __future__ import annotations

import io
import os
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from budget_app import cli, models, storage  # noqa: E402
from budget_app.errors import AppError, NotFoundError, ValidationError  # noqa: E402
from budget_app.formatting import display_width, pad, render_transactions  # noqa: E402
from budget_app.models import Transaction  # noqa: E402
from budget_app.services import SearchFilter, TransactionService  # noqa: E402
from budget_app.storage import (  # noqa: E402
    CategoryStore,
    TransactionRepository,
    backup_data_dir,
    data_lock,
    list_backups,
    restore_data_dir,
)


class ValidationTest(unittest.TestCase):
    """입력 검증 규칙."""

    def test_날짜는_형식과_실재_여부를_본다(self) -> None:
        self.assertEqual(models.parse_date("2024-02-29"), "2024-02-29")  # 윤년
        for bad in ("2024-13-40", "2023-02-29", "2024-1-5", "20240115", ""):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                models.parse_date(bad)

    def test_금액은_양의_정수만(self) -> None:
        self.assertEqual(models.parse_amount("15,000"), 15000)
        for bad in ("0", "-1", "1.5", "만원", ""):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                models.parse_amount(bad)

    def test_타입은_income_아니면_expense(self) -> None:
        self.assertEqual(models.parse_type(" EXPENSE "), "expense")
        with self.assertRaises(ValidationError):
            models.parse_type("수입")

    def test_월은_01에서_12까지(self) -> None:
        self.assertEqual(models.parse_month("2024-01"), "2024-01")
        for bad in ("2024-13", "2024-00", "2024-1", "2024"):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                models.parse_month(bad)

    def test_반복_일자는_1에서_28까지(self) -> None:
        self.assertEqual(models.parse_day("28"), 28)
        for bad in ("0", "29", "31"):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                models.parse_day(bad)


class StorageTest(unittest.TestCase):
    """파일 입출력."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.path = self.dir / "t.jsonl"

    def test_역순_읽기가_블록_경계를_넘어도_정확하다(self) -> None:
        for i in range(300):
            storage.append_jsonl(self.path, {"i": i, "memo": "한글 메모 가나다라" * 3})
        # 블록을 한 줄보다 작게 잡아 경계가 반드시 글자 중간에 걸리게 만든다
        self.assertEqual(
            [r["i"] for r in storage.iter_jsonl_reverse(self.path, block_size=16)],
            list(reversed(range(300))),
        )

    def test_깨진_줄은_건너뛰고_나머지는_살린다(self) -> None:
        storage.append_jsonl(self.path, {"i": 1})
        with self.path.open("a", encoding="utf-8") as fp:
            fp.write("{망가진 줄\n")
        storage.append_jsonl(self.path, {"i": 2})
        self.assertEqual([r["i"] for r in storage.iter_jsonl(self.path)], [1, 2])

    def test_원자적_쓰기는_임시파일을_남기지_않는다(self) -> None:
        storage.write_jsonl_atomic(self.path, ({"i": i} for i in range(3)))
        self.assertEqual(sum(1 for _ in storage.iter_jsonl(self.path)), 3)
        self.assertFalse(list(self.dir.glob("*.tmp")))

    def test_쓰기가_중간에_실패하면_원본이_그대로_남는다(self) -> None:
        storage.write_jsonl_atomic(self.path, [{"i": "원본"}])

        def 터지는_제너레이터():
            yield {"i": "새것"}
            raise RuntimeError("디스크가 가득 찼다고 치자")

        with self.assertRaises(RuntimeError):
            storage.write_jsonl_atomic(self.path, 터지는_제너레이터())
        self.assertEqual([r["i"] for r in storage.iter_jsonl(self.path)], ["원본"])
        self.assertFalse(list(self.dir.glob("*.tmp")))


class AppTestCase(unittest.TestCase):
    """저장소·서비스를 갖춘 임시 환경."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        with redirect_stdout(io.StringIO()):
            self.app = cli.build_app(self.dir)
        self.app.category_service.add("salary")

    def add(self, date: str, type: str, category: str, amount: int, **kw) -> Transaction:
        return self.app.transactions.create(
            date=date, type=type, category=category, amount=amount, **kw
        )

    def run_cli(self, *argv: str) -> tuple[int, str]:
        """CLI 를 그대로 돌리고 (종료 코드, 출력)을 돌려준다."""
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = cli.main(["--data-dir", str(self.dir), *argv])
        return code, buffer.getvalue()


class TransactionServiceTest(AppTestCase):
    def test_저장_파일이_네_개_만들어진다(self) -> None:
        names = {p.name for p in self.dir.glob("*.jsonl")}
        self.assertEqual(
            names,
            {"transactions.jsonl", "categories.jsonl", "budgets.jsonl", "recurring.jsonl"},
        )

    def test_추가하면_id가_이어서_매겨진다(self) -> None:
        first = self.add("2024-01-01", "expense", "food", 1000)
        second = self.add("2024-01-02", "expense", "food", 2000)
        self.assertEqual((first.id, second.id), ("TX-000001", "TX-000002"))

    def test_등록되지_않은_카테고리는_거부한다(self) -> None:
        with self.assertRaises(ValidationError):
            self.add("2024-01-01", "expense", "없는카테고리", 1000)

    def test_목록은_최신_등록순이고_limit_만큼만_읽는다(self) -> None:
        for day in range(1, 6):
            self.add(f"2024-01-{day:02d}", "expense", "food", day * 100)
        self.assertEqual(
            [t.id for t in self.app.transactions.latest(2)], ["TX-000005", "TX-000004"]
        )

    def test_검색_조건이_모두_걸린다(self) -> None:
        self.add("2024-01-10", "expense", "food", 1000, memo="점심", tags="meal")
        self.add("2024-02-10", "income", "salary", 9000, memo="월급", tags="fixed")
        search = self.app.transactions.search
        self.assertEqual([t.id for t in search(SearchFilter(type="income"))], ["TX-000002"])
        self.assertEqual([t.id for t in search(SearchFilter(keyword="점"))], ["TX-000001"])
        self.assertEqual([t.id for t in search(SearchFilter(tag="fixed"))], ["TX-000002"])
        self.assertEqual(
            [t.id for t in search(SearchFilter(date_from="2024-02-01"))], ["TX-000002"]
        )
        self.assertEqual([t.id for t in search(SearchFilter(category="food", type="income"))], [])

    def test_수정은_준_필드만_바꾼다(self) -> None:
        self.add("2024-01-10", "expense", "food", 1000, memo="점심", tags="meal")
        after = self.app.transactions.update("TX-000001", amount=5000)
        self.assertEqual((after.amount, after.memo, after.tags), (5000, "점심", ["meal"]))

    def test_없는_id_는_수정도_삭제도_안_된다(self) -> None:
        for action in (
            lambda: self.app.transactions.update("TX-000404", amount=1),
            lambda: self.app.transactions.delete("TX-000404"),
        ):
            with self.assertRaises(NotFoundError):
                action()

    def test_삭제하면_나머지_순서는_그대로다(self) -> None:
        for day in range(1, 4):
            self.add(f"2024-01-{day:02d}", "expense", "food", 100)
        self.app.transactions.delete("TX-000002")
        self.assertEqual(
            [t.id for t in self.app.repo.iter_all()], ["TX-000001", "TX-000003"]
        )


class SummaryTest(AppTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.add("2024-01-05", "income", "salary", 3000000)
        self.add("2024-01-10", "expense", "rent", 150000)
        self.add("2024-01-15", "expense", "food", 45000)
        self.add("2024-01-20", "expense", "transport", 20000)
        self.add("2024-02-01", "expense", "food", 5000)

    def test_그_달만_집계한다(self) -> None:
        s = self.app.budget_service.summarize("2024-01")
        self.assertEqual((s.income, s.expense, s.balance), (3000000, 215000, 2785000))
        self.assertEqual(
            s.top_expenses, [("rent", 150000), ("food", 45000), ("transport", 20000)]
        )

    def test_예산을_넘으면_초과로_본다(self) -> None:
        self.app.budget_service.set_budget("2024-01", 100000)
        s = self.app.budget_service.summarize("2024-01")
        self.assertEqual((s.usage_rate, s.is_over_budget, s.over_amount), (215.0, True, 115000))

    def test_예산_안쪽이면_사용률만_나온다(self) -> None:
        self.app.budget_service.set_budget("2024-01", 500000)
        s = self.app.budget_service.summarize("2024-01")
        self.assertEqual((s.usage_rate, s.is_over_budget), (43.0, False))

    def test_예산은_덮어쓰기지_쌓이지_않는다(self) -> None:
        self.app.budget_service.set_budget("2024-01", 100000)
        self.app.budget_service.set_budget("2024-01", 200000)
        self.assertEqual(len(self.app.budgets.list()), 1)

    def test_거래가_없는_달은_데이터_없음(self) -> None:
        self.assertTrue(self.app.budget_service.summarize("2023-12").is_empty)


class CategoryPolicyTest(AppTestCase):
    def test_쓰고_있으면_삭제를_막는다(self) -> None:
        self.add("2024-01-01", "expense", "food", 1000)
        with self.assertRaises(ValidationError):
            self.app.category_service.remove("food")
        self.assertIn("food", self.app.category_service.list())

    def test_대체_카테고리를_주면_옮기고_지운다(self) -> None:
        self.add("2024-01-01", "expense", "food", 1000)
        self.add("2024-01-02", "expense", "food", 2000)
        moved = self.app.category_service.remove("food", replace_with="etc")
        self.assertEqual(moved, 2)
        self.assertNotIn("food", self.app.category_service.list())
        self.assertEqual(self.app.repo.count_in_category("etc"), 2)

    def test_안_쓰는_카테고리는_그냥_지워진다(self) -> None:
        self.assertEqual(self.app.category_service.remove("rent"), 0)

    def test_등록되지_않은_카테고리로는_못_옮긴다(self) -> None:
        self.add("2024-01-01", "expense", "food", 1000)
        with self.assertRaises(ValidationError):
            self.app.category_service.remove("food", replace_with="없는카테고리")


class CsvTest(AppTestCase):
    def test_내보낸_파일을_다시_가져와도_값이_같다(self) -> None:
        self.add("2024-03-01", "expense", "food", 12000, memo="커피, 디저트", tags="cafe,meal")
        out = self.dir / "out.csv"
        self.assertEqual(
            self.app.csv_service.export_csv(out, SearchFilter(date_from="2024-03-01")), 1
        )

        report = self.app.csv_service.import_csv(out)
        self.assertEqual((report.imported, report.skipped), (1, 0))

        original, copied = list(self.app.repo.iter_all())
        self.assertEqual(
            (copied.date, copied.memo, copied.tags, copied.amount),
            (original.date, original.memo, original.tags, original.amount),
        )

    def test_잘못된_줄만_건너뛴다(self) -> None:
        path = self.dir / "in.csv"
        path.write_text(
            "date,type,category,amount,memo,tags\n"
            "2024-03-01,expense,food,1000,정상,\n"
            "2024-13-40,expense,food,1000,날짜오류,\n"
            "2024-03-02,expense,없는것,1000,카테고리오류,\n"
            "2024-03-03,expense,food,-5,금액오류,\n",
            encoding="utf-8",
        )
        report = self.app.csv_service.import_csv(path)
        self.assertEqual((report.imported, report.skipped), (1, 3))
        self.assertEqual(len(report.reasons), 3)

    def test_필수_컬럼이_없으면_거부한다(self) -> None:
        path = self.dir / "bad.csv"
        path.write_text("날짜,금액\n2024-03-01,1000\n", encoding="utf-8")
        with self.assertRaises(ValidationError):
            self.app.csv_service.import_csv(path)

    def test_없는_파일은_오류다(self) -> None:
        with self.assertRaises(NotFoundError):
            self.app.csv_service.import_csv(self.dir / "없음.csv")


class RecurringTest(AppTestCase):
    def test_적용하면_거래가_생기고_두_번째는_건너뛴다(self) -> None:
        self.app.recurring_service.add(day=25, type="income", category="salary", amount=2500000)
        first = self.app.recurring_service.apply("2024-04")
        self.assertEqual((len(first.created), len(first.skipped)), (1, 0))
        self.assertEqual(first.created[0].date, "2024-04-25")

        second = self.app.recurring_service.apply("2024-04")
        self.assertEqual((len(second.created), len(second.skipped)), (0, 1))

    def test_다른_달에는_다시_생긴다(self) -> None:
        self.app.recurring_service.add(day=5, type="expense", category="rent", amount=500000)
        self.app.recurring_service.apply("2024-04")
        self.assertEqual(len(self.app.recurring_service.apply("2024-05").created), 1)


class ConcurrencyTest(AppTestCase):
    """동시에 두 군데서 쓸 때 데이터가 깨지지 않는지.

    락을 넣기 전에는 둘 다 실패했다.
    같은 id 가 두 번 나오고, 재작성 도중에 추가한 줄이 사라졌다.
    """

    def test_동시에_추가해도_id가_겹치지_않는다(self) -> None:
        def add_one(i: int) -> str:
            # 저장소 객체를 따로 만들어 서로 다른 실행인 것처럼 흉내 낸다
            service = TransactionService(
                TransactionRepository(self.dir), CategoryStore(self.dir)
            )
            return service.create(
                date="2024-01-01", type="expense", category="food", amount=100 + i
            ).id

        with ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(add_one, range(24)))

        self.assertEqual(len(ids), 24)
        self.assertEqual(len(set(ids)), 24, f"id 가 겹쳤다: {sorted(ids)}")
        self.assertEqual(sum(1 for _ in self.app.repo.iter_all()), 24)

    def test_락을_잡은_쪽이_끝날_때까지_기다린다(self) -> None:
        order: list[str] = []

        def slow() -> None:
            with data_lock(self.dir):
                order.append("A 잡음")
                time.sleep(0.2)
                order.append("A 놓음")

        def fast() -> None:
            time.sleep(0.05)  # A 가 먼저 잡게 둔다
            order.append("B 시도")
            with data_lock(self.dir):
                order.append("B 들어옴")

        threads = [threading.Thread(target=slow), threading.Thread(target=fast)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(order, ["A 잡음", "B 시도", "A 놓음", "B 들어옴"])

    def test_재작성_도중에_추가한_줄이_사라지지_않는다(self) -> None:
        """os.replace 직전의 틈을 벌려서 최악의 타이밍을 만든다."""
        for i in range(30):
            self.add("2024-01-01", "expense", "food", 100 + i)

        real_replace = os.replace
        gap_open = threading.Event()

        def slow_replace(src, dst):  # type: ignore[no-untyped-def]
            gap_open.set()  # "다 읽었고 교체만 남았다"
            time.sleep(0.2)  # 현실에선 수 ms. 여기선 확실히 벌린다
            return real_replace(src, dst)

        def deleter() -> None:
            self.app.transactions.delete("TX-000015")

        def adder() -> None:
            gap_open.wait(timeout=5)  # 바로 그 틈을 노린다
            TransactionService(
                TransactionRepository(self.dir), CategoryStore(self.dir)
            ).create(date="2024-02-02", type="expense", category="food", amount=99999,
                     memo="틈에 끼어든 내역")

        storage.os.replace = slow_replace  # type: ignore[attr-defined]
        try:
            threads = [threading.Thread(target=deleter), threading.Thread(target=adder)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        finally:
            storage.os.replace = real_replace  # type: ignore[attr-defined]

        memos = [tx.memo for tx in self.app.repo.iter_all()]
        self.assertIn("틈에 끼어든 내역", memos, "재작성 도중에 추가한 줄이 사라졌다")
        self.assertEqual(len(memos), 30, "삭제 1건 + 추가 1건이면 건수가 그대로여야 한다")


class BackupRestoreTest(AppTestCase):
    """백업과 복원 (보너스 1: 파일 처리 + 운영 안전장치)."""

    def test_폴더명과_파일명_양쪽에_타임스탬프가_붙는다(self) -> None:
        self.add("2024-01-15", "expense", "food", 15000, memo="중요한 내역")
        target, names = backup_data_dir(self.dir)

        self.assertRegex(target.name, r"^\d{8}-\d{6}")
        for name in names:
            with self.subTest(name=name):
                self.assertIn(target.name, name, f"파일명에 타임스탬프가 없다: {name}")
        self.assertIn(f"transactions-{target.name}.jsonl", names)

    def test_같은_초에_두_번_백업해도_덮어쓰지_않는다(self) -> None:
        """초 단위라 이름이 겹친다. 덮어쓰면 되돌릴 자리가 사라진다."""
        self.add("2024-01-15", "expense", "food", 15000)
        first, _ = backup_data_dir(self.dir)
        second, _ = backup_data_dir(self.dir)

        self.assertNotEqual(first, second)
        self.assertTrue(first.is_dir() and second.is_dir())
        self.assertEqual(len(list_backups(self.dir)), 2)

    def test_되돌리면_지운_거래가_살아난다(self) -> None:
        self.add("2024-01-15", "expense", "food", 15000, memo="중요한 내역")
        backup_data_dir(self.dir)
        self.app.transactions.delete("TX-000001")
        self.assertEqual(sum(1 for _ in self.app.repo.iter_all()), 0)

        restore_data_dir(self.dir)

        memos = [tx.memo for tx in self.app.repo.iter_all()]
        self.assertEqual(memos, ["중요한 내역"])

    def test_되돌리기_직전_상태도_백업해_둔다(self) -> None:
        """엉뚱한 시점으로 되돌렸을 때 돌아올 자리가 있어야 한다."""
        self.add("2024-01-15", "expense", "food", 15000, memo="처음")
        old_point, _ = backup_data_dir(self.dir)
        self.add("2024-01-16", "expense", "food", 20000, memo="나중")

        _, _, safety = restore_data_dir(self.dir, old_point.name)
        self.assertEqual([tx.memo for tx in self.app.repo.iter_all()], ["처음"])

        # 복원을 취소하면 '나중' 이 다시 보인다
        restore_data_dir(self.dir, safety.name)
        self.assertEqual([tx.memo for tx in self.app.repo.iter_all()], ["처음", "나중"])

    def test_없는_시점이나_백업_자체가_없으면_오류다(self) -> None:
        self.add("2024-01-15", "expense", "food", 15000)
        with self.assertRaises(NotFoundError):
            restore_data_dir(self.dir)  # 아직 백업이 하나도 없다

        backup_data_dir(self.dir)
        with self.assertRaises(NotFoundError):
            restore_data_dir(self.dir, "19990101-000000")

    def test_복원한_파일은_타임스탬프가_떼진_이름이다(self) -> None:
        self.add("2024-01-15", "expense", "food", 15000)
        backup_data_dir(self.dir)
        _, restored, _ = restore_data_dir(self.dir)
        self.assertIn("transactions.jsonl", restored)
        self.assertTrue((self.dir / "transactions.jsonl").exists())


class FormattingTest(unittest.TestCase):
    def test_한글은_두_칸으로_센다(self) -> None:
        self.assertEqual(display_width("점심"), 4)
        self.assertEqual(display_width("a점심"), 5)

    def test_칸_수_기준으로_채운다(self) -> None:
        self.assertEqual(display_width(pad("점심", 10)), 10)
        self.assertEqual(display_width(pad("food", 10)), 10)
        self.assertEqual(pad("긴글자긴글자", 4), "긴글자긴글자")  # 넘으면 자르지 않는다

    def test_제목줄과_구분선_폭이_같다(self) -> None:
        tx = Transaction(
            id="TX-000001", date="2024-01-15", type="expense", category="food", amount=15000
        )
        title, rule = list(render_transactions([tx]))[:2]
        self.assertEqual(display_width(title), display_width(rule))

    def test_결과가_없으면_안내만_나온다(self) -> None:
        self.assertEqual(list(render_transactions([])), ["[안내] 조건에 맞는 거래가 없습니다."])


class CliTest(AppTestCase):
    """명령 한 줄을 실제로 실행해 종료 코드까지 본다."""

    def test_정상_명령은_0으로_끝난다(self) -> None:
        self.add("2024-01-01", "expense", "food", 1000)
        for argv in (
            ("list",),
            ("list", "--limit", "1"),
            ("search", "--type", "expense"),
            ("summary", "--month", "2024-01"),
            ("budget", "list"),
            ("category", "list"),
            ("recurring", "list"),
            ("backup",),
        ):
            with self.subTest(argv=argv):
                code, _ = self.run_cli(*argv)
                self.assertEqual(code, 0)

    def test_오류는_0이_아닌_코드로_끝난다(self) -> None:
        cases = (
            ("list", "--limit", "0"),
            ("summary", "--month", "2024-13"),
            ("update", "--id", "TX-000404", "--amount", "1"),
            ("delete", "--id", "TX-000404"),
            ("budget", "set", "--month", "2024-01"),
            ("export", "--out", "x.csv"),
            ("import", "--from", "없는파일.csv"),
            ("recurring", "apply"),
        )
        for argv in cases:
            with self.subTest(argv=argv):
                code, out = self.run_cli(*argv)
                self.assertNotEqual(code, 0)
                self.assertIn("[오류]", out)
                self.assertNotIn("Traceback", out)

    def test_예산을_넘기면_경고_문구가_뜬다(self) -> None:
        self.add("2024-01-10", "expense", "food", 200000)
        self.run_cli("budget", "set", "--month", "2024-01", "--amount", "100000")
        _, out = self.run_cli("summary", "--month", "2024-01")
        self.assertIn("[경고]", out)
        self.assertIn("사용률 200.0%", out)

    def test_저장_폴더는_옵션으로_바꿀_수_있다(self) -> None:
        other = self.dir / "다른폴더"
        with redirect_stdout(io.StringIO()):
            code = cli.main(["--data-dir", str(other), "list"])
        self.assertEqual(code, 0)
        self.assertTrue((other / "transactions.jsonl").exists())


class _FakeMsvcrt:
    """Windows 의 msvcrt 를 흉내 내는 가짜. 호출 순서만 기록한다.

    macOS/Linux 에는 msvcrt 가 아예 없어서 Windows 분기를 실행해 볼 수 없다.
    실기 검증은 못 하더라도 "어느 함수를 어떤 인자로 부르는가"는 여기서 고정한다.
    """

    LK_LOCK = 1
    LK_UNLCK = 0

    def __init__(self, fail_times: int = 0) -> None:
        self.calls: list[tuple[int, int]] = []
        self.fail_times = fail_times

    def locking(self, fd: int, mode: int, nbytes: int) -> None:
        self.calls.append((mode, nbytes))
        if mode == self.LK_LOCK and self.fail_times > 0:
            self.fail_times -= 1
            raise OSError("Permission denied")


class WindowsLockTest(unittest.TestCase):
    """fcntl 이 없는 환경(Windows)에서도 쓰기가 직렬화되는지."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.dir = Path(self.tmp) / "data"
        self._fcntl = storage.fcntl
        self._msvcrt = storage.msvcrt

    def tearDown(self) -> None:
        storage.fcntl = self._fcntl
        storage.msvcrt = self._msvcrt

    def test_fcntl_이_없으면_msvcrt_로_락을_잡는다(self) -> None:
        fake = _FakeMsvcrt()
        storage.fcntl = None
        storage.msvcrt = fake
        with storage.data_lock(self.dir):
            pass
        modes = [mode for mode, _ in fake.calls]
        self.assertEqual(modes, [fake.LK_LOCK, fake.LK_UNLCK])

    def test_락이_잡힐_때까지_다시_시도한다(self) -> None:
        fake = _FakeMsvcrt(fail_times=2)   # 두 번 실패하고 세 번째에 성공
        storage.fcntl = None
        storage.msvcrt = fake
        with storage.data_lock(self.dir):
            pass
        lock_attempts = [m for m, _ in fake.calls if m == fake.LK_LOCK]
        self.assertEqual(len(lock_attempts), 3)

    def test_끝내_못_잡으면_조용히_넘어가지_않는다(self) -> None:
        fake = _FakeMsvcrt(fail_times=10**6)   # 계속 실패
        storage.fcntl = None
        storage.msvcrt = fake
        original = storage.LOCK_WAIT_SECONDS
        storage.LOCK_WAIT_SECONDS = 0           # 상한을 0으로 두어 즉시 포기하게
        try:
            with self.assertRaises(AppError):
                with storage.data_lock(self.dir):
                    pass
        finally:
            storage.LOCK_WAIT_SECONDS = original

    def test_락_수단이_하나도_없으면_경고만_하고_통과한다(self) -> None:
        storage.fcntl = None
        storage.msvcrt = None
        reached = False
        with storage.data_lock(self.dir):
            reached = True
        self.assertTrue(reached, "락이 없어도 작업 자체는 진행되어야 한다")


if __name__ == "__main__":
    unittest.main(verbosity=2)
