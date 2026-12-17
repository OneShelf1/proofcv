"""Importers: turn the candidate's own files into unverified, quote-backed facts.

Pure functions, no database. LinkedIn and GitHub are parsed by code only; PDF, DOCX and the
brain dump are read locally, stripped of contact data, biodata and private answers, and sent
to the AI provider as text only. Every fact is code-checked against its source quote.
"""

from app.importers.base import (
    NO_AI_WARNING,
    FactChecker,
    ImportFailed,
    ImportResult,
    make_evidence,
    parse_evidence,
)
from app.importers.documents import import_braindump, import_resume_docx, import_resume_pdf
from app.importers.github import import_github
from app.importers.linkedin import import_linkedin_zip
from app.importers.merge import merge_duplicates, merge_duplicates_with_notes

__all__ = [
    "NO_AI_WARNING",
    "FactChecker",
    "ImportFailed",
    "ImportResult",
    "import_braindump",
    "import_github",
    "import_linkedin_zip",
    "import_resume_docx",
    "import_resume_pdf",
    "make_evidence",
    "merge_duplicates",
    "merge_duplicates_with_notes",
    "parse_evidence",
]
