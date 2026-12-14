"""python -m budget_app 로 실행되는 진입점."""

import sys

from .cli import main

if __name__ == "__main__":
    # 정상 종료 0, 오류 종료는 0이 아닌 값
    sys.exit(main(sys.argv[1:]))
