r"""Prepare cue text for translation and put the translations back together.

The rules (``CONTRIBUTING.md`` → Design decisions):

- Cues containing ``♪`` or ``♫`` are copied unchanged, and so are cues with nothing but formatting.
- Leading ASS override tags (e.g. ``{\an8}``) are set aside and put back; other ASS tags are dropped.
- HTML-style tags (``<i>``, ``<b>``, ``<u>``, ``<font …>``) are stripped. If a single tag wraps the whole cue, or a
  whole dialogue line, it is put back around the translation; otherwise the inner formatting is lost.
- Lines starting with a dialogue dash are translated one speaker at a time, keeping the dash.
- An upper-case speaker label at the start of a cue or dialogue line (e.g. ``JOHN:``) is kept untranslated.
- The lines of a cue (or of one speaker) are joined with spaces for translation, and the translation is re-wrapped to
  the original number of lines at word boundaries.

This module is pure: no network or filesystem access.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

MUSIC_SYMBOLS = ("♪", "♫")

_ASS_TAG = re.compile(r"\{\\[^}]*\}")
_LEADING_ASS_TAGS = re.compile(r"(?:\{\\[^}]*\})+")
_HTML_TAG = re.compile(r"</?(?:i|b|u|font)(?:\s[^>]*)?>", re.IGNORECASE)
_WRAPPED = re.compile(r"<(?P<name>i|b|u|font)(?:\s[^>]*)?>(?P<inner>.*)</(?P=name)\s*>", re.IGNORECASE | re.DOTALL)
_DASH = re.compile(r"-+\s*")
_LABEL = re.compile(r"(?P<label>[^\s:][^:]{0,29}):(?:\s+|$)")
_LABEL_PUNCTUATION = frozenset(" .'&-")
_MIN_LABEL_LETTERS = 2


@dataclass(frozen=True, slots=True)
class _Unit:
    """The whole cue, or one speaker's dialogue line(s): translated as one text."""

    original: str  # the unit's lines as they were, kept when there is nothing to translate
    prefix: str  # wrapping tag, dialogue dash and speaker label, put back before the translation
    text: str  # plain text to translate; empty when the unit is formatting only
    suffix: str  # closing tag
    line_count: int


@dataclass(frozen=True, slots=True)
class PreparedCue:
    """A cue split into the plain texts to translate, with what is needed to rebuild it.

    Attributes:
        original: The cue text as read.
        lost_formatting: Whether formatting inside the cue is dropped from the translation.
    """

    original: str
    lost_formatting: bool
    _head: str
    _tail: str
    _units: tuple[_Unit, ...]

    @property
    def texts(self) -> list[str]:
        """The plain texts to translate, in order; empty when the cue is copied unchanged."""
        return [unit.text for unit in self._units if unit.text]

    def finish(self, translations: Sequence[str]) -> str:
        """Rebuild the cue from the translations of :attr:`texts`.

        Args:
            translations: One translation per text, in order.

        Returns:
            The translated cue, with its formatting, dashes and labels put back.

        Raises:
            ValueError: If the number of translations does not match :attr:`texts`.
        """
        if len(translations) != len(self.texts):
            msg = f"Expected {len(self.texts)} translations, got {len(translations)}."
            raise ValueError(msg)
        if not translations:
            return self.original
        remaining = iter(translations)
        lines: list[str] = []
        for unit in self._units:
            if not unit.text:
                lines.extend(unit.original.split("\n"))
                continue
            wrapped = rewrap(next(remaining), unit.line_count)
            wrapped[0] = unit.prefix + wrapped[0]
            wrapped[-1] += unit.suffix
            lines.extend(wrapped)
        return self._head + "\n".join(lines) + self._tail


def is_music(content: str) -> bool:
    """Tell whether a cue is music, which is copied unchanged.

    Args:
        content: The cue text.

    Returns:
        Whether it contains ``♪`` or ``♫``.
    """
    return any(symbol in content for symbol in MUSIC_SYMBOLS)


def prepare_cue(content: str) -> PreparedCue:
    """Split a cue into the plain texts to translate.

    Args:
        content: The cue text, with LF line breaks.

    Returns:
        The prepared cue; its :attr:`~PreparedCue.texts` is empty if the cue is copied unchanged.
    """
    if is_music(content):
        return PreparedCue(content, lost_formatting=False, _head="", _tail="", _units=())
    leading = _LEADING_ASS_TAGS.match(content)
    head = leading.group() if leading else ""
    body = _ASS_TAG.sub("", content[len(head) :])
    lost = body != content[len(head) :]
    open_tag, body, close_tag = _unwrap(body)
    units: list[_Unit] = []
    for group in _speaker_groups(body.split("\n")):
        unit, unit_lost = _prepare_unit(group)
        units.append(unit)
        lost = lost or unit_lost
    if not any(unit.text for unit in units):
        return PreparedCue(content, lost_formatting=False, _head="", _tail="", _units=())
    return PreparedCue(content, lost_formatting=lost, _head=head + open_tag, _tail=close_tag, _units=tuple(units))


def rewrap(text: str, line_count: int) -> list[str]:
    """Break text into lines at word boundaries, with line lengths as even as possible.

    Args:
        text: The text; its whitespace, including line breaks, only separates words.
        line_count: The number of lines wanted.

    Returns:
        ``line_count`` non-empty lines, or one line per word if there are fewer words, or ``[""]`` if there are none.
    """
    words = text.split()
    count = max(1, min(line_count, len(words)))
    if count == 1:
        return [" ".join(words)]
    offsets = [0]
    for word in words:
        offsets.append(offsets[-1] + len(word))

    def width(start: int, end: int) -> int:
        return offsets[end] - offsets[start] + end - start - 1

    # best[k][j]: lowest sum of squared line widths for the first j words on k lines, and where the last line starts.
    infinity = float("inf")
    best: list[list[tuple[float, int]]] = [[(infinity, 0)] * (len(words) + 1) for _ in range(count + 1)]
    best[0][0] = (0, 0)
    for lines in range(1, count + 1):
        for end in range(lines, len(words) - (count - lines) + 1):
            best[lines][end] = min(
                (best[lines - 1][start][0] + width(start, end) ** 2, start) for start in range(lines - 1, end)
            )
    result: list[str] = []
    end = len(words)
    for lines in range(count, 0, -1):
        start = best[lines][end][1]
        result.append(" ".join(words[start:end]))
        end = start
    return result[::-1]


def _unwrap(text: str) -> tuple[str, str, str]:
    """Split ``<tag>inner</tag>`` into its opening tag, inner text and closing tag, if one tag wraps all of ``text``."""
    match = _WRAPPED.fullmatch(text)
    if match is None or _HTML_TAG.search(match.group("inner")):
        return "", text, ""
    return text[: match.start("inner")], match.group("inner"), text[match.end("inner") :]


def _starts_with_dash(line: str) -> bool:
    return _HTML_TAG.sub("", line).lstrip().startswith("-")


def _speaker_groups(lines: list[str]) -> list[list[str]]:
    """Group lines by speaker: each line starting with a dash starts a new group."""
    groups: list[list[str]] = []
    for line in lines:
        if not groups or _starts_with_dash(line):
            groups.append([line])
        else:
            groups[-1].append(line)
    return groups


def _prepare_unit(lines: list[str]) -> tuple[_Unit, bool]:
    original = "\n".join(lines)
    outer_dash = ""
    open_tag, inner, close_tag = _unwrap(original)
    if not open_tag:
        # "- <i>text</i>": the tag wraps the whole dialogue line after its dash.
        dash = _DASH.match(original.lstrip())
        if dash:
            outer_dash = dash.group()
            open_tag, inner, close_tag = _unwrap(original.lstrip()[len(outer_dash) :])
            if not open_tag:
                outer_dash, inner = "", original
    stripped = _HTML_TAG.sub("", inner)
    lost = stripped != inner
    parts = [line.strip() for line in stripped.split("\n") if line.strip()]
    if not parts:
        return _Unit(original, "", "", "", 0), False
    dash = None if outer_dash else _DASH.match(parts[0])
    inner_dash = dash.group() if dash else ""
    first = parts[0][len(inner_dash) :]
    label = _speaker_label(first)
    first = first[len(label) :]
    text = " ".join([first, *parts[1:]]).strip()
    if not text:
        return _Unit(original, "", "", "", 0), False
    prefix = outer_dash + open_tag + inner_dash + label
    return _Unit(original, prefix, text, close_tag, len(parts)), lost


def _speaker_label(line: str) -> str:
    """Return the speaker label at the start of ``line`` with the space after it, or ``""``."""
    match = _LABEL.match(line)
    if match is None:
        return ""
    label = match.group("label")
    letters = sum(char.isalpha() for char in label)
    valid = all(char.isalnum() or char in _LABEL_PUNCTUATION for char in label)
    if valid and label.isupper() and letters >= _MIN_LABEL_LETTERS and label[0].isalpha():
        return match.group()
    return ""
