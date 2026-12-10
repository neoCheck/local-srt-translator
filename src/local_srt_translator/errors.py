"""Exception hierarchy for local-srt-translator.

Library modules raise these exceptions and never print or exit; ``cli.py`` maps them to messages and exit codes.
"""


class LocalSrtTranslatorError(Exception):
    """Base class for every error raised by local-srt-translator."""


class ConfigError(LocalSrtTranslatorError):
    """Invalid options or configuration, detected before any file is processed."""


class InputError(LocalSrtTranslatorError):
    """An input file cannot be read or parsed."""


class MediaError(InputError):
    """A media file cannot be opened or its subtitles cannot be extracted."""


class UnsupportedCodecError(MediaError):
    """The selected subtitle stream is not SubRip."""


class NoSuitableStreamError(MediaError):
    """No subtitle stream could be selected automatically."""


class ModelError(LocalSrtTranslatorError):
    """A translation model is unavailable or cannot be downloaded or installed."""


class TranslationError(LocalSrtTranslatorError):
    """Translating cues failed."""


class OutputError(LocalSrtTranslatorError):
    """An output file cannot be written."""


class OutputClashError(OutputError):
    """Several inputs map to the same output, or an output would overwrite an input."""


class OutputLockedError(OutputError):
    """The output file is in use by another process."""
