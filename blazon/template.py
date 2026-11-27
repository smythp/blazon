"""Tokenizer, parser, and evaluator for Blazon templates.

The checked-in EBNF is the language definition. This module deliberately uses no
regular expressions: templates are tokenized once at map load, parsed into an AST,
and later rendered by walking that tree.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence


@dataclass(frozen=True)
class Position:
    line: int
    column: int


@dataclass(frozen=True)
class Token:
    kind: str
    value: str
    position: Position


class TemplateSyntaxError(ValueError):
    def __init__(self, message: str, token: Token):
        self.message = message
        self.token = token
        display = "end of template" if token.kind == "EOF" else repr(token.value)
        super().__init__(
            f"{message} at line {token.position.line}, "
            f"column {token.position.column}; offending token {display}"
        )


@dataclass(frozen=True)
class Literal:
    text: str


@dataclass(frozen=True)
class Hole:
    segments: tuple[str | int, ...]

    @property
    def path(self) -> str:
        result = ""
        for segment in self.segments:
            if isinstance(segment, int):
                result += f"[{segment}]"
            elif result:
                result += f".{segment}"
            else:
                result = segment
        return result


TemplateNode = Literal | Hole


@dataclass(frozen=True)
class Template:
    nodes: tuple[TemplateNode, ...]


class TemplateTokenizer:
    """A stateful, character-by-character tokenizer for the template grammar."""

    def __init__(self, source: str):
        self.source = source
        self.offset = 0
        self.line = 1
        self.column = 1
        self.in_hole = False

    def tokens(self) -> tuple[Token, ...]:
        result: list[Token] = []
        while self.offset < len(self.source):
            result.append(self._next_token())
        result.append(Token("EOF", "", Position(self.line, self.column)))
        return tuple(result)

    def _next_token(self) -> Token:
        if not self.in_hole:
            return self._outside_hole()
        return self._inside_hole()

    def _outside_hole(self) -> Token:
        position = Position(self.line, self.column)
        current = self._peek()
        following = self._peek(1)
        if current == "{" and following == "{":
            self._advance()
            self._advance()
            return Token("TEXT", "{", position)
        if current == "}" and following == "}":
            self._advance()
            self._advance()
            return Token("TEXT", "}", position)
        if current == "{":
            self._advance()
            self.in_hole = True
            return Token("OPEN", "{", position)
        if current == "}":
            self._advance()
            return Token("UNMATCHED_CLOSE", "}", position)

        text: list[str] = []
        while self.offset < len(self.source) and self._peek() not in "{}":
            text.append(self._advance())
        return Token("TEXT", "".join(text), position)

    def _inside_hole(self) -> Token:
        position = Position(self.line, self.column)
        current = self._peek()
        if current == "}":
            self._advance()
            self.in_hole = False
            return Token("CLOSE", "}", position)
        single_character_tokens = {
            ".": "DOT",
            "[": "LBRACKET",
            "]": "RBRACKET",
        }
        if current in single_character_tokens:
            self._advance()
            return Token(single_character_tokens[current], current, position)
        if self._is_identifier_start(current):
            value = [self._advance()]
            while self.offset < len(self.source) and self._is_identifier_rest(
                self._peek()
            ):
                value.append(self._advance())
            return Token("IDENTIFIER", "".join(value), position)
        if current.isascii() and current.isdigit():
            value = [self._advance()]
            while (
                self.offset < len(self.source)
                and self._peek().isascii()
                and self._peek().isdigit()
            ):
                value.append(self._advance())
            return Token("INDEX", "".join(value), position)
        self._advance()
        return Token("INVALID", current, position)

    def _peek(self, distance: int = 0) -> str:
        index = self.offset + distance
        return self.source[index] if index < len(self.source) else ""

    def _advance(self) -> str:
        character = self.source[self.offset]
        self.offset += 1
        if character == "\n":
            self.line += 1
            self.column = 1
        else:
            self.column += 1
        return character

    @staticmethod
    def _is_identifier_start(character: str) -> bool:
        return character == "_" or (character.isascii() and character.isalpha())

    @classmethod
    def _is_identifier_rest(cls, character: str) -> bool:
        return (
            cls._is_identifier_start(character)
            or (character.isascii() and character.isdigit())
            or character == "-"
        )


class TemplateParser:
    def __init__(self, source: str):
        self.tokens = TemplateTokenizer(source).tokens()
        self.offset = 0

    def parse(self) -> Template:
        nodes: list[TemplateNode] = []
        while self.current.kind != "EOF":
            if self.current.kind == "TEXT":
                nodes.append(Literal(self._take().value))
            elif self.current.kind == "OPEN":
                nodes.append(self._parse_hole())
            elif self.current.kind == "UNMATCHED_CLOSE":
                raise TemplateSyntaxError("unmatched closing brace", self.current)
            else:
                raise TemplateSyntaxError(
                    "expected literal text or a hole", self.current
                )
        return Template(tuple(nodes))

    def _parse_hole(self) -> Hole:
        self._expect("OPEN", "expected opening brace")
        first = self._expect("IDENTIFIER", "expected a path identifier")
        segments: list[str | int] = [first.value]
        while self.current.kind != "CLOSE":
            if self.current.kind == "DOT":
                self._take()
                segments.append(
                    self._expect("IDENTIFIER", "expected an identifier after '.'").value
                )
            elif self.current.kind == "LBRACKET":
                self._take()
                index = self._expect("INDEX", "expected a non-negative array index")
                self._expect("RBRACKET", "expected ']' after array index")
                segments.append(int(index.value))
            elif self.current.kind == "EOF":
                raise TemplateSyntaxError("unclosed template hole", self.current)
            else:
                raise TemplateSyntaxError("expected '.', '[', or '}'", self.current)
        self._take()
        return Hole(tuple(segments))

    @property
    def current(self) -> Token:
        return self.tokens[self.offset]

    def _take(self) -> Token:
        token = self.current
        self.offset += 1
        return token

    def _expect(self, kind: str, message: str) -> Token:
        if self.current.kind != kind:
            raise TemplateSyntaxError(message, self.current)
        return self._take()


class UnresolvedPath(KeyError):
    def __init__(self, path: str):
        self.path = path
        super().__init__(path)


def parse_template(source: str) -> Template:
    return TemplateParser(source).parse()


def render_template(template: Template, context: Mapping[str, Any]) -> str:
    pieces: list[str] = []
    for node in template.nodes:
        if isinstance(node, Literal):
            pieces.append(node.text)
            continue
        value = _resolve(context, node)
        pieces.append(_display(value))
    return "".join(pieces)


def _resolve(context: Mapping[str, Any], hole: Hole) -> Any:
    value: Any = context
    for segment in hole.segments:
        try:
            if isinstance(segment, int):
                if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
                    raise TypeError
                value = value[segment]
            else:
                if not isinstance(value, Mapping):
                    raise TypeError
                value = value[segment]
        except (IndexError, KeyError, TypeError):
            raise UnresolvedPath(hole.path) from None
        if value is None:
            raise UnresolvedPath(hole.path)
    return value


def _display(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    raise TypeError(f"template value {value!r} is not scalar")
