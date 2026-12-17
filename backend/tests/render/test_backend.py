"""Pure tests for the Typst backend's token substitution and error handling (no Typst needed)."""

from __future__ import annotations

import sys
import types

import pytest

from app.render import RenderError
from app.render.typst_backend import _Tokens, compile_pdf


def test_inserted_text_is_never_rescanned_for_tokens():
    tokens = _Tokens()
    first = tokens.add("Experience")  # pcvtok00000x
    name = tokens.add("pcvtok00000x and pcvtok00005x")  # looks like tokens itself
    source = f'#set document(author: "{name}")\n= {first}\n{name}\n'
    out = tokens.substitute(source)
    # Inside the string literal: the literal text, escaped for a string, not re-expanded.
    assert 'author: "pcvtok00000x and pcvtok00005x"' in out
    # In markup: the literal text, not "Experience" and not an index error.
    lines = out.splitlines()
    assert lines[1] == "= Experience"
    assert lines[2] == "pcvtok00000x and pcvtok00005x"


def test_quotes_in_candidate_text_do_not_open_string_literals():
    tokens = _Tokens()
    a = tokens.add('He said "hi')
    b = tokens.add('bye" #x')
    out = tokens.substitute(f'{a} "{b}"')
    assert out == 'He said \\"hi "bye\\" #x"'


def test_typst_compile_errors_become_render_errors_without_diagnostics(monkeypatch):
    class TypstError(Exception):
        pass

    class Compiler:
        def __init__(self, **_kwargs):
            pass

        def compile(self, **_kwargs):
            raise TypstError("expected comma at 'Asha Rao asha@example.com'")

    fake = types.ModuleType("typst")
    fake.Compiler = Compiler  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "typst", fake)
    monkeypatch.setattr("app.render.typst_backend._package_path", lambda: "/nonexistent")
    with pytest.raises(RenderError) as caught:
        compile_pdf("= x")
    assert "asha" not in str(caught.value).lower()
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__
