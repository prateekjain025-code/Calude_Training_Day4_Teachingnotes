"""PHI scrubbing via Presidio. FAILS CLOSED: if Presidio (and its spaCy model) cannot load, deidentify() raises
DeidentificationUnavailable instead of quietly returning weakly-scrubbed text.

The regex fallback exists only as an explicit, dev-only opt-in (allow_fallback=True / privacy.allow_regex_fallback).
It cannot find names, dates of birth or record numbers, so text it processes must never be called de-identified,
logged, or treated as safe for PHI."""
import logging
import re

log = logging.getLogger(__name__)

_FALLBACK = [
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "<SSN>"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"), "<EMAIL>"),
    (re.compile(r"\b(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}\b"), "<PHONE>"),
    (re.compile(r"\b(?:0?[1-9]|1[0-2])[/-](?:0?[1-9]|[12]\d|3[01])[/-](?:19|20)?\d{2}\b"), "<DATE>"),
    (re.compile(r"\b(?:MRN|medical record(?: number| no\.?)?|member id|policy (?:number|no\.?))[:#\s]*[A-Z0-9-]{4,}\b", re.I), "<ID>"),
]
_engine = None
_warned = False


class DeidentificationUnavailable(RuntimeError):
    pass


def _load_engine():
    global _engine
    if _engine is None:
        try:
            from presidio_analyzer import AnalyzerEngine
            from presidio_anonymizer import AnonymizerEngine
            _engine = (AnalyzerEngine(), AnonymizerEngine())
        except Exception as e:      # ImportError, or OSError when the spaCy model is missing
            raise DeidentificationUnavailable(
                "PHI de-identification is required but Presidio is not usable "
                f"({type(e).__name__}: {e}). Install presidio-analyzer, presidio-anonymizer and a spaCy model "
                "(python -m spacy download en_core_web_lg). For non-PHI development only, set "
                "privacy.allow_regex_fallback: true.") from e
    return _engine


def presidio_available() -> bool:
    try:
        _load_engine()
        return True
    except DeidentificationUnavailable:
        return False


def deidentify(text: str, allow_fallback: bool = False) -> str:
    try:
        analyzer, anonymizer = _load_engine()
    except DeidentificationUnavailable:
        if not allow_fallback:
            raise
        global _warned
        if not _warned:                                   # once per process: this runs for every document and every rebuild
            _warned = True
            log.warning("Presidio unavailable: using the regex fallback, which does NOT remove names, "
                        "DOBs or most identifiers. Do not use with real PHI.")
        for pat, repl in _FALLBACK:
            text = pat.sub(repl, text)
        return text
    results = analyzer.analyze(text=text, language="en")
    return anonymizer.anonymize(text=text, analyzer_results=results).text
