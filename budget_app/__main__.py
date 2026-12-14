"""python -m budget_app 로 실행되는 진입점."""

import sys

from .cli import main

if __name__ == "__main__":
    # main() 이 돌려준 값이 그대로 프로세스 종료 코드가 된다.
    #   0 정상 / 1 오류(잘못된 입력·없는 데이터·파일 문제)
    #   2 는 argparse 가 직접 낸다 (없는 명령, 필수 옵션 누락)
    sys.exit(main(sys.argv[1:]))
