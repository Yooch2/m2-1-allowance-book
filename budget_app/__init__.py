"""budget_app - 콘솔 용돈 기입장.

계층 구조
    models      : 데이터 구조와 입력 검증
    errors      : 사용자에게 보여줄 오류 타입
    decorators  : 공통 관심사(예외/로그/시간 측정)
    storage     : 파일 입출력 (JSONL 읽기·쓰기)
    services    : 업무 규칙 (검색·요약·CSV 입출력)
    formatting  : 콘솔 출력 포맷
    cli         : 명령어 해석과 대화형 입력
"""

__version__ = "1.0.0"
