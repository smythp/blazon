"""Immutable structured diagnostics for receiver-shape validation."""
from dataclasses import dataclass


_DECIMAL_CHUNK = 1_000_000_000


def _safe_decimal(value: int) -> str:
    """Render a nonnegative integer without unbounded decimal conversion."""
    if value == 0:
        return "0"
    chunks: list[int] = []
    while value:
        value, remainder = divmod(value, _DECIMAL_CHUNK)
        chunks.append(remainder)
    result = str(chunks.pop())
    while chunks:
        part = str(chunks.pop())
        result += "0" * (9 - len(part)) + part
    return result


def _pointer(path: tuple[str | int, ...]) -> str:
    rendered: list[str] = []
    for segment in path:
        if isinstance(segment, int):
            token = _safe_decimal(segment)
        else:
            token = segment.replace("~", "~0").replace("/", "~1")
        rendered.append("/" + token)
    return "".join(rendered)


@dataclass(frozen=True, slots=True, repr=False)
class Violation:
    path: tuple[str | int, ...]
    code: str
    expected: str
    actual_kind: str
    message: str

    @property
    def pointer(self) -> str:
        return _pointer(self.path)

    def __repr__(self) -> str:
        return (
            f"Violation(pointer={self.pointer!r}, code={self.code!r}, "
            f"expected={self.expected!r}, actual_kind={self.actual_kind!r}, "
            f"message={self.message!r})"
        )

    def __str__(self) -> str:
        return self.message
