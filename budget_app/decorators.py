"""공통 관심사를 모아 둔 데코레이터.

예외 처리·실행 로그·시간 측정은 거의 모든 명령에 필요하지만
'용돈 기입장'이라는 본래 일과는 아무 상관이 없다. 그래서 각 함수 안에
try/except 와 print 를 흩뿌리는 대신 여기로 뽑아 두고 @ 로 붙인다.
기능 함수는 성공 경로만 쓰면 되고, 출력 문구를 바꿀 때도 여기 한 곳만 고친다.
"""

from __future__ import annotations

import functools
import logging
import sys
import time
from collections.abc import Callable
from typing import Any, TypeVar

from .errors import EXIT_ERROR, AppError

log = logging.getLogger("budget_app")

T = TypeVar("T")


def setup_logging(verbose: bool) -> None:
    """--verbose 일 때만 로그를 stderr 로 내보낸다.

    일반 출력(stdout)과 섞이지 않게 stream 을 stderr 로 고정했다.
    """
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.WARNING,
        format="[%(levelname)s] %(name)s: %(message)s",
        stream=sys.stderr,
    )


def handle_errors(func: Callable[..., int]) -> Callable[..., int]:
    """예상한 오류는 '원인 + 힌트'로, 예상 못 한 오류도 한 줄로 출력한다.

    스택트레이스를 사용자에게 보여주지 않는 대신,
    --verbose 를 켜면 로그로 원래 예외를 남긴다.
    반환값이 그대로 프로세스 종료 코드가 된다.
    """

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> int:
        try:
            return func(*args, **kwargs)
        except AppError as exc:
            print(f"[오류] {exc.reason}")
            if exc.hint:
                print(f"[힌트] {exc.hint}")
            log.debug("AppError in %s", func.__name__, exc_info=True)
            return EXIT_ERROR
        except KeyboardInterrupt:
            print("\n[중단] 사용자가 입력을 취소했습니다.")
            return EXIT_ERROR
        except OSError as exc:
            print(f"[오류] 파일을 다룰 수 없습니다: {exc.strerror or exc}")
            print("[힌트] 저장 폴더의 경로와 읽기/쓰기 권한을 확인하세요.")
            log.debug("OSError in %s", func.__name__, exc_info=True)
            return EXIT_ERROR
        except Exception as exc:  # noqa: BLE001 - 스택트레이스 노출을 막는 마지막 방어선
            print(f"[오류] 예상하지 못한 문제가 발생했습니다: {type(exc).__name__}")
            print("[힌트] --verbose 옵션을 붙여 다시 실행하면 자세한 로그가 보입니다.")
            log.debug("unexpected error in %s", func.__name__, exc_info=True)
            return EXIT_ERROR

    return wrapper


def log_call(func: Callable[..., T]) -> Callable[..., T]:
    """어떤 함수가 어떤 인자로 불렸는지 로그에 남긴다."""

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> T:
        log.debug("call %s(args=%s, kwargs=%s)", func.__name__, args[1:], kwargs)
        result = func(*args, **kwargs)
        log.debug("done %s", func.__name__)
        return result

    return wrapper


def timed(func: Callable[..., T]) -> Callable[..., T]:
    """실행 시간을 재서 로그에 남긴다.

    파일을 통째로 다시 쓰는 update/delete 같은 무거운 작업에 붙여 두면
    데이터가 늘었을 때 어디가 느려지는지 바로 보인다.
    """

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> T:
        started = time.perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            elapsed = (time.perf_counter() - started) * 1000
            log.debug("%s 소요 %.1fms", func.__name__, elapsed)

    return wrapper
