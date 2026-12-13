"""Tiny gettext-style translation: ``tr("English text")`` returns the Arabic text when Arabic is active.

English strings are the keys, so code stays readable and a missing
translation simply falls back to English.
"""
from __future__ import annotations

_LANG = "en"
_AR: dict = {}


def set_language(lang: str) -> None:
    global _LANG, _AR
    _LANG = "ar" if lang == "ar" else "en"
    if _LANG == "ar" and not _AR:
        from .i18n_ar import AR

        _AR = AR


def language() -> str:
    return _LANG


def is_rtl() -> bool:
    return _LANG == "ar"


def tr(text: str, **kw) -> str:
    out = _AR.get(text, text) if _LANG == "ar" else text
    if kw:
        try:
            return out.format(**kw)
        except (KeyError, IndexError, ValueError):
            return text.format(**kw)
    return out


def num(n) -> str:
    """Numbers stay Western digits (as on most Arabic school systems' printouts)."""
    return str(n)
