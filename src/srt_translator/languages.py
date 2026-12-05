"""ISO 639 language codes, used to match subtitle language tags against the source language."""

# Tags that name no specific language: undetermined, multiple, uncoded, and no linguistic content.
_UNSPECIFIED = frozenset({"und", "mul", "mis", "zxx"})

# ISO 639-1 code -> ISO 639-2 codes: the terminology (T) code first, then the bibliographic (B) code when it differs.
# Generated from the Library of Congress table: https://www.loc.gov/standards/iso639-2/ISO-639-2_utf-8.txt
_ISO_639_1_TO_2: dict[str, tuple[str, ...]] = {
    "aa": ("aar",),
    "ab": ("abk",),
    "ae": ("ave",),
    "af": ("afr",),
    "ak": ("aka",),
    "am": ("amh",),
    "an": ("arg",),
    "ar": ("ara",),
    "as": ("asm",),
    "av": ("ava",),
    "ay": ("aym",),
    "az": ("aze",),
    "ba": ("bak",),
    "be": ("bel",),
    "bg": ("bul",),
    "bi": ("bis",),
    "bm": ("bam",),
    "bn": ("ben",),
    "bo": ("bod", "tib"),
    "br": ("bre",),
    "bs": ("bos",),
    "ca": ("cat",),
    "ce": ("che",),
    "ch": ("cha",),
    "co": ("cos",),
    "cr": ("cre",),
    "cs": ("ces", "cze"),
    "cu": ("chu",),
    "cv": ("chv",),
    "cy": ("cym", "wel"),
    "da": ("dan",),
    "de": ("deu", "ger"),
    "dv": ("div",),
    "dz": ("dzo",),
    "ee": ("ewe",),
    "el": ("ell", "gre"),
    "en": ("eng",),
    "eo": ("epo",),
    "es": ("spa",),
    "et": ("est",),
    "eu": ("eus", "baq"),
    "fa": ("fas", "per"),
    "ff": ("ful",),
    "fi": ("fin",),
    "fj": ("fij",),
    "fo": ("fao",),
    "fr": ("fra", "fre"),
    "fy": ("fry",),
    "ga": ("gle",),
    "gd": ("gla",),
    "gl": ("glg",),
    "gn": ("grn",),
    "gu": ("guj",),
    "gv": ("glv",),
    "ha": ("hau",),
    "he": ("heb",),
    "hi": ("hin",),
    "ho": ("hmo",),
    "hr": ("hrv",),
    "ht": ("hat",),
    "hu": ("hun",),
    "hy": ("hye", "arm"),
    "hz": ("her",),
    "ia": ("ina",),
    "id": ("ind",),
    "ie": ("ile",),
    "ig": ("ibo",),
    "ii": ("iii",),
    "ik": ("ipk",),
    "io": ("ido",),
    "is": ("isl", "ice"),
    "it": ("ita",),
    "iu": ("iku",),
    "ja": ("jpn",),
    "jv": ("jav",),
    "ka": ("kat", "geo"),
    "kg": ("kon",),
    "ki": ("kik",),
    "kj": ("kua",),
    "kk": ("kaz",),
    "kl": ("kal",),
    "km": ("khm",),
    "kn": ("kan",),
    "ko": ("kor",),
    "kr": ("kau",),
    "ks": ("kas",),
    "ku": ("kur",),
    "kv": ("kom",),
    "kw": ("cor",),
    "ky": ("kir",),
    "la": ("lat",),
    "lb": ("ltz",),
    "lg": ("lug",),
    "li": ("lim",),
    "ln": ("lin",),
    "lo": ("lao",),
    "lt": ("lit",),
    "lu": ("lub",),
    "lv": ("lav",),
    "mg": ("mlg",),
    "mh": ("mah",),
    "mi": ("mri", "mao"),
    "mk": ("mkd", "mac"),
    "ml": ("mal",),
    "mn": ("mon",),
    "mr": ("mar",),
    "ms": ("msa", "may"),
    "mt": ("mlt",),
    "my": ("mya", "bur"),
    "na": ("nau",),
    "nb": ("nob",),
    "nd": ("nde",),
    "ne": ("nep",),
    "ng": ("ndo",),
    "nl": ("nld", "dut"),
    "nn": ("nno",),
    "no": ("nor",),
    "nr": ("nbl",),
    "nv": ("nav",),
    "ny": ("nya",),
    "oc": ("oci",),
    "oj": ("oji",),
    "om": ("orm",),
    "or": ("ori",),
    "os": ("oss",),
    "pa": ("pan",),
    "pi": ("pli",),
    "pl": ("pol",),
    "ps": ("pus",),
    "pt": ("por",),
    "qu": ("que",),
    "rm": ("roh",),
    "rn": ("run",),
    "ro": ("ron", "rum"),
    "ru": ("rus",),
    "rw": ("kin",),
    "sa": ("san",),
    "sc": ("srd",),
    "sd": ("snd",),
    "se": ("sme",),
    "sg": ("sag",),
    "si": ("sin",),
    "sk": ("slk", "slo"),
    "sl": ("slv",),
    "sm": ("smo",),
    "sn": ("sna",),
    "so": ("som",),
    "sq": ("sqi", "alb"),
    "sr": ("srp",),
    "ss": ("ssw",),
    "st": ("sot",),
    "su": ("sun",),
    "sv": ("swe",),
    "sw": ("swa",),
    "ta": ("tam",),
    "te": ("tel",),
    "tg": ("tgk",),
    "th": ("tha",),
    "ti": ("tir",),
    "tk": ("tuk",),
    "tl": ("tgl",),
    "tn": ("tsn",),
    "to": ("ton",),
    "tr": ("tur",),
    "ts": ("tso",),
    "tt": ("tat",),
    "tw": ("twi",),
    "ty": ("tah",),
    "ug": ("uig",),
    "uk": ("ukr",),
    "ur": ("urd",),
    "uz": ("uzb",),
    "ve": ("ven",),
    "vi": ("vie",),
    "vo": ("vol",),
    "wa": ("wln",),
    "wo": ("wol",),
    "xh": ("xho",),
    "yi": ("yid",),
    "yo": ("yor",),
    "za": ("zha",),
    "zh": ("zho", "chi"),
    "zu": ("zul",),
}

_ALIASES: dict[str, frozenset[str]] = {
    code: frozenset((two, *three)) for two, three in _ISO_639_1_TO_2.items() for code in (two, *three)
}


def normalize_language(tag: str | None) -> str | None:
    """Reduce a language tag to its lowercase primary language subtag.

    Args:
        tag: A language tag such as ``"eng"``, ``"FR"`` or ``"en-US"``, or ``None``.

    Returns:
        The primary subtag (``"en-US"`` -> ``"en"``), or ``None`` when the tag is missing, blank, or names no
        specific language (``"und"``, ``"mul"``, ``"mis"``, ``"zxx"``).
    """
    if tag is None:
        return None
    primary = tag.strip().replace("_", "-").split("-", 1)[0].lower()
    if not primary or primary in _UNSPECIFIED:
        return None
    return primary


def languages_match(tag: str | None, language: str) -> bool:
    """Tell whether a language tag denotes the given language.

    ISO 639-1 codes and both ISO 639-2 codes are equivalent: ``"fr"``, ``"fra"`` and ``"fre"`` all match each other.
    Codes missing from the ISO 639-1 table only match themselves.

    Args:
        tag: The language tag to test, for example a subtitle stream's ``language`` metadata.
        language: The language to look for, for example the source language ``"en"``.

    Returns:
        ``True`` if both name the same language; ``False`` if they differ or either is missing or unspecified.
    """
    wanted = normalize_language(language)
    found = normalize_language(tag)
    if wanted is None or found is None:
        return False
    return found in _ALIASES.get(wanted, frozenset({wanted}))
