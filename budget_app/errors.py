"""사용자에게 그대로 보여줄 오류 타입.

스택트레이스를 띄우지 않고 '원인 + 해결 힌트'만 출력하기 위해,
예상 가능한 실패는 전부 AppError 로 바꿔서 올려보낸다.
"""

EXIT_OK = 0
EXIT_ERROR = 1


class AppError(Exception):
    """원인(reason)과 해결 힌트(hint)를 들고 다니는 오류."""

    def __init__(self, reason: str, hint: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.hint = hint

    def __str__(self) -> str:
        return self.reason


class ValidationError(AppError):
    """입력값이 규칙에 맞지 않을 때."""


class NotFoundError(AppError):
    """찾는 데이터가 없을 때."""
