import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))


class FakeAnalyzer:
    def analyze(self, text, language):
        return [n for n in ("Jane Roe",) if n in text]


class FakeAnonymizer:
    def anonymize(self, text, analyzer_results):
        for n in analyzer_results:
            text = text.replace(n, "<PERSON>")
        return NS(text=text)


@pytest.fixture(autouse=True)
def fake_presidio(monkeypatch):
    """Default: a working de-identifier, so tests never depend on the heavy Presidio install.
    Tests of the 'Presidio unavailable' paths use the `no_presidio` fixture instead."""
    from rag.ingest import deid
    monkeypatch.setattr(deid, "_engine", (FakeAnalyzer(), FakeAnonymizer()))


@pytest.fixture
def no_presidio(monkeypatch):
    from rag.ingest import deid
    monkeypatch.setattr(deid, "_engine", None)
    monkeypatch.setitem(sys.modules, "presidio_analyzer", None)     # makes `import presidio_analyzer` raise ImportError
