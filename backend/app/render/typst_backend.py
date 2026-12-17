"""Plan -> RenderCV model -> Typst source -> PDF bytes. No headless browser.

RenderCV builds the document (classic theme, single column, standard headings). Every piece of
candidate text is passed to RenderCV as an opaque lowercase token and swapped for properly
escaped Typst afterwards, so no bullet text is ever read as Markdown or Typst markup (``*``,
``_``, ``#``, `` ` ``, ``<``, ``//``, `` - `` and the like print literally).

Contact details exist only inside this call: they are never logged and never written anywhere
but a private temporary directory that is removed when the call returns.
"""

from __future__ import annotations

import atexit
import functools
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from .errors import RenderError, RendererUnavailable
from .plan import Plan

RENDERER_VERSION = "rendercv-classic-single-column-v1"

_TOKEN_RE = re.compile(r"[Pp]cvtok(\d{5})x")
# One scan over RenderCV's output: either a string literal (tokens inside it become escaped
# string text) or a bare token (escaped markup). Text put in by a substitution is never scanned
# again, so candidate text that happens to look like a token or a quote cannot be re-expanded.
_LITERAL_OR_TOKEN_RE = re.compile(r'"(?P<literal>[^"\n]*)"|[Pp]cvtok(?P<token>\d{5})x')
# Characters with a meaning in Typst markup. Typst accepts a backslash before any of them.
_TYPST_SPECIAL = frozenset("\\#$@*_[]<>~`/=+-'\".")


def escape_typst_markup(text: str) -> str:
    """Escape text so Typst prints it literally in markup mode (one line, no markup)."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    return "".join("\\" + ch if ch in _TYPST_SPECIAL else ch for ch in text)


def escape_typst_string(text: str) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    return text.replace("\\", "\\\\").replace('"', '\\"')


@dataclass(frozen=True)
class _Value:
    text: str
    markup: str | None = None  # raw Typst to use in markup mode instead of the escaped text


class _Tokens:
    def __init__(self) -> None:
        self.values: list[_Value] = []

    def add(self, text: str, markup: str | None = None) -> str:
        self.values.append(_Value(text, markup))
        return f"pcvtok{len(self.values) - 1:05d}x"

    def heading(self, text: str) -> str:
        # RenderCV title-cases an all-lowercase section key; a capitalised key is kept as is.
        return "P" + self.add(text)[1:]

    def substitute(self, source: str) -> str:
        def in_string(match: re.Match[str]) -> str:
            return escape_typst_string(self.values[int(match.group(1))].text)

        def replace(match: re.Match[str]) -> str:
            literal = match.group("literal")
            if literal is not None:
                # The literal is RenderCV's own text; only its tokens are replaced, once.
                return '"' + _TOKEN_RE.sub(in_string, literal) + '"'
            value = self.values[int(match.group("token"))]
            return value.markup if value.markup is not None else escape_typst_markup(value.text)

        return _LITERAL_OR_TOKEN_RE.sub(replace, source)


def _design(compact: bool) -> dict[str, Any]:
    margin = "0.5in" if compact else "0.6in"
    return {
        "theme": "classic",
        "page": {
            "size": "a4",
            "top_margin": margin,
            "bottom_margin": margin,
            "left_margin": margin,
            "right_margin": margin,
            "show_footer": False,
            "show_top_note": False,
        },
        "colors": {
            "body": "rgb(0, 0, 0)",
            "name": "rgb(0, 0, 0)",
            "headline": "rgb(0, 0, 0)",
            "connections": "rgb(0, 0, 0)",
            "section_titles": "rgb(0, 45, 98)",
            "links": "rgb(0, 0, 0)",
        },
        "typography": {
            "line_spacing": "0.45em" if compact else "0.55em",
            "alignment": "left",
            "font_family": "Source Sans 3",
            "font_size": {
                "body": "9.5pt" if compact else "10pt",
                "name": "20pt" if compact else "22pt",
                "connections": "9pt" if compact else "9.5pt",
                "section_titles": "1.2em",
            },
        },
        "links": {"underline": False, "show_external_link_icon": False},
        "header": {
            "alignment": "center",
            "space_below_name": "0.3cm" if compact else "0.4cm",
            "space_below_headline": "0.2cm",
            "space_below_connections": "0.3cm" if compact else "0.4cm",
            "connections": {
                "show_icons": False,
                "hyperlink": True,
                "separator": "|",
                "space_between_connections": "0.25cm",
            },
        },
        "section_titles": {
            "type": "with_full_line",
            "space_above": "0.3cm" if compact else "0.4cm",
            "space_below": "0.15cm" if compact else "0.2cm",
        },
        "sections": {
            "allow_page_break": True,
            "space_between_regular_entries": "0.6em" if compact else "0.9em",
            "space_between_text_based_entries": "0.2em" if compact else "0.3em",
            "show_time_spans_in": [],
        },
        "entries": {
            # One column: the date sits on the entry's first line, not in a side column.
            "date_and_location_width": "0cm",
            "space_between_columns": "0cm",
            "side_space": "0cm",
            "allow_page_break": True,
            "short_second_row": True,
            "highlights": {"bullet": "•", "space_left": "0.1cm"},
        },
        "templates": {
            "normal_entry": {
                "main_column": "NAME\nSUMMARY\nHIGHLIGHTS",
                "date_and_location_column": "",
            },
        },
    }


def _rendercv_input(plan: Plan, tokens: _Tokens, compact: bool, today: date) -> dict[str, Any]:
    sections: dict[str, list[Any]] = {}
    for section in plan.sections:
        key = tokens.heading(section.heading)
        if section.style == "text":
            sections[key] = [tokens.add(line) for line in section.lines]
        elif section.style == "bullets":
            sections[key] = [{"bullet": tokens.add(line)} for line in section.lines]
        else:
            items = []
            for entry in section.entries:
                parts = []
                if entry.title:
                    parts.append(f"**{tokens.add(entry.title)}**")
                if entry.subtitle:
                    parts.append(tokens.add(entry.subtitle))
                name = ", ".join(parts)
                if entry.date:
                    name = f"{name} | {tokens.add(entry.date)}" if name else tokens.add(entry.date)
                item: dict[str, Any] = {"name": name or tokens.add("", markup="")}
                if entry.detail:
                    item["summary"] = tokens.add(entry.detail)
                if entry.lines:
                    item["highlights"] = [tokens.add(line) for line in entry.lines]
                items.append(item)
            sections[key] = items

    cv: dict[str, Any] = {}
    if plan.name:
        cv["name"] = tokens.add(plan.name)
    if plan.connections:
        cv["custom_connections"] = [
            {
                "placeholder": tokens.add(
                    connection.text,
                    markup=(
                        f'#link("{escape_typst_string(connection.url)}")'
                        f"[{escape_typst_markup(connection.text)}]"
                        if connection.url
                        else None
                    ),
                ),
                "url": None,
                "fontawesome_icon": "link",
            }
            for connection in plan.connections
        ]
    cv["sections"] = sections
    return {
        "cv": cv,
        "design": _design(compact),
        "settings": {"current_date": today.isoformat(), "pdf_title": "Resume"},
    }


def _font_paths() -> list[Path]:
    try:
        import rendercv_fonts  # noqa: PLC0415 - optional, part of rendercv[full]
    except ImportError:
        return []
    return [Path(p) for p in rendercv_fonts.paths_to_font_folders]


@functools.cache
def _package_path() -> Path:
    """A Typst package directory holding RenderCV's bundled ``@preview/rendercv`` package.

    Same layout as ``rendercv.renderer.pdf_png.get_package_path`` (which cannot be imported
    without ``rendercv-fonts``), so compiling never downloads anything.
    """
    import rendercv.renderer  # noqa: PLC0415

    bundled = Path(rendercv.renderer.__file__).parent / "rendercv_typst"
    manifest = (bundled / "typst.toml").read_text(encoding="utf-8")
    match = re.search(r'^\s*version\s*=\s*"([^"]+)"', manifest, re.MULTILINE)
    if match is None:  # pragma: no cover - packaging error in rendercv
        raise RendererUnavailable("RenderCV's bundled Typst package has no version")
    root = Path(tempfile.mkdtemp(prefix="proofcv-typst-pkg-"))
    atexit.register(shutil.rmtree, str(root), True)
    target = root / "preview" / "rendercv" / match.group(1)
    target.mkdir(parents=True)
    for name in ("typst.toml", "lib.typ"):
        shutil.copy2(bundled / name, target / name)
    return root


def typst_source(plan: Plan, *, compact: bool = False, today: date | None = None) -> str:
    """The Typst document for a plan (contact details included: never log the result)."""
    from rendercv.renderer.templater.templater import render_full_template  # noqa: PLC0415
    from rendercv.schema.rendercv_model_builder import (  # noqa: PLC0415
        build_rendercv_model_from_commented_map,
    )

    tokens = _Tokens()
    data = _rendercv_input(plan, tokens, compact, today or date.today())
    model = build_rendercv_model_from_commented_map(data)
    source = render_full_template(model, "typst")
    if not _font_paths():
        # Without rendercv-fonts, fall back to a font compiled into Typst itself.
        source = source.replace('"Source Sans 3"', '"Libertinus Serif"')
    return tokens.substitute(source)


def compile_pdf(source: str) -> bytes:
    """Compile Typst source to PDF bytes in a private temporary directory."""
    try:
        import typst  # noqa: PLC0415 - optional, part of rendercv[full]
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise RendererUnavailable("PDF rendering needs RenderCV's full extra (typst)") from exc

    with tempfile.TemporaryDirectory(prefix="proofcv-render-") as tmp:
        path = Path(tmp) / "resume.typ"
        path.write_text(source, encoding="utf-8")
        compiler = typst.Compiler(
            root=tmp,
            font_paths=[str(p) for p in _font_paths()],
            ignore_system_fonts=True,
            package_path=str(_package_path()),
        )
        try:
            pdf = compiler.compile(input=str(path), format="pdf")
        except Exception:
            # Fixed message, no chained cause: Typst diagnostics quote source spans, which can
            # hold contact details or bullet text, and must not reach logs or tracebacks.
            raise RenderError("Typst could not compile the resume") from None
    if not isinstance(pdf, bytes | bytearray):  # pragma: no cover - typst returns bytes
        raise RenderError("Typst returned no PDF")
    return bytes(pdf)


def render_plan(plan: Plan, *, compact: bool = False, today: date | None = None) -> bytes:
    return compile_pdf(typst_source(plan, compact=compact, today=today))
