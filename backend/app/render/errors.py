"""Errors raised by the resume renderer. Messages never hold contact data or bullet text."""

from __future__ import annotations


class RenderError(Exception):
    """The resume could not be rendered."""


class RendererUnavailable(RenderError):  # noqa: N818 - reads better at the call site
    """The Typst compiler (RenderCV's ``full`` extra: ``typst`` + ``rendercv-fonts``) is missing."""


class UnverifiedFactError(RenderError):
    """A resume line cites no fact, or a fact that is unknown, unverified or private.

    The honesty checks drop such lines before a resume is stored; the renderer refuses them as a
    second line of defence instead of printing a claim without proof.
    """


class PageLimitExceeded(RenderError):  # noqa: N818 - name fixed by the shared interface
    """The rendered PDF is longer than the template or the request allows."""

    def __init__(self, page_count: int, limit: int) -> None:
        self.page_count = page_count
        self.limit = limit
        super().__init__(f"resume renders to {page_count} pages; the limit is {limit}")
