"""Tests for the cue text rules: music, tags, dialogue dashes, speaker labels and re-wrapping."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from local_srt_translator.text import is_music, prepare_cue, rewrap


def translate(content: str) -> str:
    """Prepare a cue, "translate" each text by upper-casing it, and rebuild the cue."""
    prepared = prepare_cue(content)
    return prepared.finish([text.upper() for text in prepared.texts])


@pytest.mark.parametrize(
    ("content", "texts", "result"),
    [
        ("Hello, world.", ["Hello, world."], "HELLO, WORLD."),
        ("This subtitle has\ntwo lines.", ["This subtitle has two lines."], "THIS SUBTITLE\nHAS TWO LINES."),
        ("- Who's there?\n- It's me.", ["Who's there?", "It's me."], "- WHO'S THERE?\n- IT'S ME."),
        ("-Who's there?\n-It's me.", ["Who's there?", "It's me."], "-WHO'S THERE?\n-IT'S ME."),
        ("Who's there?\n- Me.", ["Who's there?", "Me."], "WHO'S THERE?\n- ME."),
        ("- A long line that\ncontinues here.\n- Short.", ["A long line that continues here.", "Short."], None),
        ("<i>Somewhere far away.</i>", ["Somewhere far away."], "<i>SOMEWHERE FAR AWAY.</i>"),
        ("<i>Two lines\nin italics.</i>", ["Two lines in italics."], "<i>TWO LINES\nIN ITALICS.</i>"),
        ("<i>- Hi.\n- Bye.</i>", ["Hi.", "Bye."], "<i>- HI.\n- BYE.</i>"),
        ("<i>- Hi.</i>\n- Bye.", ["Hi.", "Bye."], "<i>- HI.</i>\n- BYE."),
        ("- <i>Hi.</i>\n- <b>JOHN: Bye.</b>", ["Hi.", "Bye."], "- <i>HI.</i>\n- <b>JOHN: BYE.</b>"),
        ('<font color="#ff0000">Red.</font>', ["Red."], '<font color="#ff0000">RED.</font>'),
        ("JOHN: Over here!", ["Over here!"], "JOHN: OVER HERE!"),
        ("- MAN 2: Run!\n- DR. SMITH: Why?", ["Run!", "Why?"], "- MAN 2: RUN!\n- DR. SMITH: WHY?"),
        ("{\\an8}Upstairs.", ["Upstairs."], "{\\an8}UPSTAIRS."),
        ("{\\an8}{\\pos(10,10)}<i>Up.</i>", ["Up."], "{\\an8}{\\pos(10,10)}<i>UP.</i>"),
    ],
)
def test_rules(content: str, texts: list[str], result: str | None) -> None:
    """Each rule sends the right plain texts and rebuilds the cue around their translations."""
    prepared = prepare_cue(content)

    assert prepared.texts == texts
    assert not prepared.lost_formatting
    if result is not None:
        assert translate(content) == result


def test_continuation_lines_are_rewrapped_per_speaker() -> None:
    """A speaker's continuation lines are joined, then the translation is re-wrapped to as many lines."""
    assert translate("- A long line that\ncontinues here.\n- Short.") == "- A LONG LINE THAT\nCONTINUES HERE.\n- SHORT."


@pytest.mark.parametrize(
    ("content", "texts", "result"),
    [
        ("<i>Some</i> italic <b>words</b>.", ["Some italic words."], "SOME ITALIC WORDS."),
        ("<i>a</i> <i>b</i>", ["a b"], "A B"),
        ('{\\an8}<b>Upstairs,</b> <font color="#ffff00">now</font>.', ["Upstairs, now."], "{\\an8}UPSTAIRS, NOW."),
        ("Inner {\\i1}ASS{\\i0} tags.", ["Inner ASS tags."], "INNER ASS TAGS."),
        ("<i>a <b>b</b></i>", ["a b"], "A B"),
        ("- <i>a</i> b", ["a b"], "- A B"),
    ],
)
def test_inner_formatting_is_dropped_and_reported(content: str, texts: list[str], result: str) -> None:
    """Formatting that does not wrap a whole cue or dialogue line is stripped, and the cue is flagged."""
    prepared = prepare_cue(content)

    assert prepared.texts == texts
    assert prepared.lost_formatting
    assert translate(content) == result


@pytest.mark.parametrize(
    "content",
    [
        "♪ La la la ♪",
        "<i>♫ Humming ♫</i>",
        "{\\an8}",
        "<i></i>",
        "<b> </b>\n{\\an2}",
        "-",
        "JOHN:",
    ],
)
def test_cues_copied_unchanged(content: str) -> None:
    """Music and formatting-only cues send nothing to translate and come back unchanged."""
    prepared = prepare_cue(content)

    assert prepared.texts == []
    assert not prepared.lost_formatting
    assert prepared.finish([]) == content


def test_formatting_only_lines_are_kept_in_a_translated_cue() -> None:
    """A dialogue line with nothing to translate is kept as it was."""
    assert translate("- Hello.\n-") == "- HELLO.\n-"


@pytest.mark.parametrize(
    "line",
    [
        "Note: lower-case words are not a label.",
        "10:30 is the time.",
        "A: one letter is not a label.",
        "A VERY LONG LABEL THAT GOES ON AND ON: text",
        "NARRATOR (V.O.): parentheses are not allowed.",
        "1ST: starts with a digit.",
    ],
)
def test_text_that_is_not_a_speaker_label(line: str) -> None:
    """Only short upper-case labels starting with a letter are set aside."""
    assert prepare_cue(line).texts == [line]


def test_speaker_labels_may_use_accented_letters() -> None:
    """Labels are recognised by case, so non-ASCII capitals work too."""
    assert translate("ÉLODIE: Bonjour.") == "ÉLODIE: BONJOUR."


def test_finish_checks_the_number_of_translations() -> None:
    """Rebuilding with the wrong number of translations is a programming error."""
    with pytest.raises(ValueError, match="Expected 2 translations, got 1"):
        prepare_cue("- A\n- B").finish(["a"])


def test_is_music() -> None:
    """Either music symbol marks a music cue."""
    assert is_music("♪ x")
    assert is_music("x ♫")
    assert not is_music("x")


@pytest.mark.parametrize(
    ("text", "line_count", "lines"),
    [
        ("one two three four", 2, ["one two", "three four"]),
        ("a b c", 1, ["a b c"]),
        ("a b", 3, ["a", "b"]),
        ("", 2, [""]),
        ("  spaced\n out  ", 1, ["spaced out"]),
        ("I am going to the supermarket", 2, ["I am going to", "the supermarket"]),
    ],
)
def test_rewrap(text: str, line_count: int, lines: list[str]) -> None:
    """Lines break at word boundaries with lengths as even as possible."""
    assert rewrap(text, line_count) == lines


words = st.lists(st.text(st.characters(exclude_categories=("Z", "Cc", "Cs")), min_size=1, max_size=12), max_size=25)


@given(words=words, line_count=st.integers(min_value=1, max_value=4))
def test_rewrap_keeps_every_word_and_the_line_count(words: list[str], line_count: int) -> None:
    """Re-wrapping keeps all words in order and gives the wanted number of non-empty lines when possible."""
    lines = rewrap(" ".join(words), line_count)

    assert " ".join(lines).split() == words
    assert len(lines) == max(1, min(line_count, len(words)))
    if words:
        assert all(line and line == line.strip() for line in lines)


plain_lines = st.lists(
    st.lists(st.text(st.characters(categories=("L", "N")), min_size=1, max_size=8), min_size=1, max_size=5).map(
        " ".join
    ),
    min_size=1,
    max_size=3,
)


@given(lines=plain_lines, tag=st.sampled_from(["", "i", "b", "u"]))
def test_identity_translation_keeps_words_lines_and_wrapping_tag(lines: list[str], tag: str) -> None:
    """With an identity translation, a plain cue keeps its words and line count, and a wrapping tag is restored."""
    body = "\n".join(lines)
    content = f"<{tag}>{body}</{tag}>" if tag else body
    prepared = prepare_cue(content)

    result = prepared.finish(prepared.texts)

    inner = result.removeprefix(f"<{tag}>").removesuffix(f"</{tag}>") if tag else result
    assert inner.split() == body.split()
    assert len(result.split("\n")) == len(lines)
    assert result.startswith(f"<{tag}>") == bool(tag)
    assert not prepared.lost_formatting
