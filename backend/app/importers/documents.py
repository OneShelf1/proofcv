"""Resume PDF / DOCX and brain-dump importers: local text extraction, then the AI fact call.

1. Text is extracted **locally** (pypdf, python-docx). File bytes never go to an AI provider.
2. Code finds the contact block (email, phone, links, name, city) and removes it, together with
   biodata values and private form answers (CTC, notice period, relocation, work authorisation).
3. Only that cleaned text goes to ``provider.extract_facts(text, kind)``, and only that text is
   stored as the source. If the candidate's name is not known (not found in a resume header,
   and no stored contact passed in; notes always need the stored contact) nothing is sent to
   the AI: a name that cannot be found cannot be removed.
4. Every proposed fact is code-checked (:class:`app.importers.base.FactChecker`): the quote must
   be an exact span of the source text; numbers, metrics, skills, titles, organisations and
   dates must be backed by it (see :mod:`app.importers.support`); private answers are rerouted
   and biodata and contact data are dropped. Facts start ``unverified``.

With ``AI_PROVIDER=none`` (the provider raises ``AIUnavailable``) or invalid AI output, the
code-only parser (:mod:`app.importers.resume_parser`) proposes draft facts copied word for word
from the same cleaned text; they pass the same FactChecker and start ``unverified``.
"""

from __future__ import annotations

import io
import logging
import zipfile

from app.ai.redact import ContactDataLeak
from app.domain import AIOutputInvalid, AIUnavailable, ContactInfo
from app.importers.base import NO_AI_WARNING, FactChecker, ImportFailed, ImportResult
from app.importers.contact import prepare_for_ai
from app.importers.resume_parser import CODE_PARSER_WARNING, parse_text

logger = logging.getLogger("proofcv.importers")

# The name could not be found, so it cannot be removed: the text is not sent to the AI.
NO_NAME_WARNING = (
    "Your name could not be found at the top of this file, so it could not be removed and the "
    "text was not sent to the AI. Save your name in Contact details and import again, or add "
    "facts by form."
)
NO_NAME_NOTES_WARNING = (
    "Notes are sent to the AI only once your name is saved in Contact details, so it can be "
    "removed first. The notes were saved: add your name and import again, or add facts by form."
)
LEAK_MESSAGE = (
    "Contact details could not be removed safely from this text, so it was not sent to the AI. "
    "Add facts by form."
)

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TEXT_CHARS = 60_000
MAX_PDF_PAGES = 50
# Limits on the DOCX zip package, checked before python-docx inflates it (decompression bomb).
DOCX_MAX_MEMBER_BYTES = 20 * 1024 * 1024
DOCX_MAX_TOTAL_BYTES = 50 * 1024 * 1024
DOCX_MAX_ENTRIES = 1000
DOCX_MAX_RATIO = 200
_DOCX_TOO_BIG = "This Word file expands to too much data to read safely. Save a smaller copy."


def _check_docx_package(data: bytes) -> None:
    """Reject zip packages whose uncompressed size, entry count or ratio is unsafe."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise ImportFailed("This file could not be read as a Word (.docx) document.") from exc
    if len(infos) > DOCX_MAX_ENTRIES:
        raise ImportFailed(_DOCX_TOO_BIG)
    total = 0
    for info in infos:
        if info.file_size > DOCX_MAX_MEMBER_BYTES:
            raise ImportFailed(_DOCX_TOO_BIG)
        if info.file_size > 1024 * 1024 and info.file_size > DOCX_MAX_RATIO * max(
            info.compress_size, 1
        ):
            raise ImportFailed(_DOCX_TOO_BIG)
        total += info.file_size
    if total > DOCX_MAX_TOTAL_BYTES:
        raise ImportFailed(_DOCX_TOO_BIG)


_BIODATA_NAMES = {
    "date_of_birth": "date of birth",
    "father_name": "father's name",
    "mother_name": "mother's name",
    "spouse_name": "spouse's name",
    "gender": "gender",
    "marital_status": "marital status",
    "religion": "religion",
    "caste": "caste/category",
    "nationality": "nationality",
    "full_address": "address",
    "passport": "passport number",
    "pan": "PAN",
    "aadhaar": "Aadhaar",
    "photo_placeholder": "photo",
    "declaration": "declaration",
    "hometown": "hometown",
    "age": "age",
    "parent_occupation": "parent's occupation",
    "blood_group": "blood group",
    "personal_details": "age or marital status",
}


def pdf_text(data: bytes) -> str:
    """Text of every page (pypdf ``extract_text``), joined with newlines. Local only."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    if len(data) > MAX_FILE_BYTES:
        raise ImportFailed("The PDF is too large (10 MB max).")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ImportFailed("The PDF is password-protected. Upload an unlocked copy.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ImportFailed(f"The PDF has too many pages ({MAX_PDF_PAGES} max).")
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except ImportFailed:
        raise
    except (PdfReadError, NotImplementedError) as exc:
        raise ImportFailed(
            "This PDF could not be read (damaged, or an unsupported encryption)."
        ) from exc
    except Exception as exc:  # noqa: BLE001 - malformed page content raises anything
        raise ImportFailed("This file could not be read as a PDF.") from exc


def docx_text(data: bytes) -> tuple[str, int]:
    """(body paragraphs joined with newlines, number of non-empty table cells not read)."""
    import docx
    from docx.opc.exceptions import PackageNotFoundError

    if len(data) > MAX_FILE_BYTES:
        raise ImportFailed("The DOCX is too large (10 MB max).")
    _check_docx_package(data)
    try:
        doc = docx.Document(io.BytesIO(data))
    except (PackageNotFoundError, ValueError, KeyError, OSError) as exc:
        raise ImportFailed("This file could not be read as a Word (.docx) document.") from exc
    except Exception as exc:  # noqa: BLE001 - zip/xml errors from a corrupt file
        raise ImportFailed("This file could not be read as a Word (.docx) document.") from exc
    try:
        paras = "\n".join(p.text for p in doc.paragraphs)
        cells = sum(
            1 for t in doc.tables for row in t.rows for cell in row.cells if cell.text.strip()
        )
    except Exception as exc:  # noqa: BLE001 - malformed document XML
        raise ImportFailed("This file could not be read as a Word (.docx) document.") from exc
    return paras, cells


def _import_with_ai(
    kind: str, label: str, raw_text: str, provider, *, with_name: bool, contact: ContactInfo | None
) -> ImportResult:
    warnings: list[str] = []
    if len(raw_text) > MAX_TEXT_CHARS:
        raw_text = raw_text[:MAX_TEXT_CHARS]
        warnings.append("The text is very long; only the first part was read.")
    try:
        prepared = prepare_for_ai(raw_text, with_name=with_name, known=contact)
    except ContactDataLeak as exc:
        # Only the kinds are logged, never the values.
        logger.warning("import %s: contact data left after redaction (%s)", kind, exc.kinds)
        raise ImportFailed(LEAK_MESSAGE) from exc
    text = prepared.text
    private_answers = dict(prepared.private_answers)
    if prepared.biodata:
        names = ", ".join(_BIODATA_NAMES.get(k, k) for k in prepared.biodata)
        warnings.append(f"Left out personal biodata ({names}); it never goes on a resume.")
    if private_answers:
        warnings.append(
            "Found private form answers (notice period, CTC, relocation or work authorisation). "
            "They are kept as private answers and never go on a resume."
        )
    if not text.strip():
        warnings.append("No text was found (a scanned image?). Add facts by form.")
        return ImportResult(
            kind, label, text, [], prepared.contact, private_answers or None, warnings
        )

    if not prepared.name_known:
        warnings.append(NO_NAME_WARNING if with_name else NO_NAME_NOTES_WARNING)
        return ImportResult(
            kind, label, text, [], prepared.contact, private_answers or None, warnings
        )

    code_only = False
    try:
        proposals = provider.extract_facts(text, kind)
    except (AIUnavailable, AIOutputInvalid):
        # No AI (or unusable output): a code-only parser copies draft facts word for word.
        proposals = parse_text(text, kind)
        code_only = True

    # Contact checks on each fact use everything known: the stored contact and this file's.
    guard = contact or prepared.contact
    if contact is not None and prepared.contact is not None:
        guard = ContactInfo(
            name=contact.name or prepared.contact.name,
            email=contact.email or prepared.contact.email,
            phone=contact.phone or prepared.contact.phone,
            city=contact.city or prepared.contact.city,
            links=tuple(dict.fromkeys((*contact.links, *prepared.contact.links))),
        )
    checker = FactChecker(kind, text, guard)
    facts = checker.check_all(list(proposals or []), code=code_only)
    if code_only:
        warnings.append(CODE_PARSER_WARNING if facts else NO_AI_WARNING)
    for key, value in checker.private_answers.items():
        if key == "notes":
            private_answers.setdefault("notes", [])
            private_answers["notes"] += [n for n in value if n not in private_answers["notes"]]
        else:
            private_answers.setdefault(key, value)
    # Counts only: no fact text, quote or personal value is logged.
    logger.info(
        "import %s: %d proposed, %d kept, dropped %s",
        kind,
        len(proposals or []),
        len(facts),
        {k: v for k, v in checker.counts.items() if v},
    )
    return ImportResult(
        kind,
        label,
        text,
        facts,
        prepared.contact,
        private_answers or None,
        warnings + checker.warnings,
    )


def import_resume_pdf(data: bytes, provider, *, contact: ContactInfo | None = None) -> ImportResult:
    """Import an old resume PDF (text extracted locally; contact block kept out of the AI call).

    ``contact``: the candidate's stored contact, if known, so its values are removed as well.
    If neither the file's header nor ``contact`` gives the name, nothing is sent to the AI.
    """
    return _import_with_ai(
        "pdf", "Resume (PDF)", pdf_text(data), provider, with_name=True, contact=contact
    )


def import_resume_docx(
    data: bytes, provider, *, contact: ContactInfo | None = None
) -> ImportResult:
    """Import an old resume DOCX (body paragraphs; table cells are not read)."""
    text, table_cells = docx_text(data)
    result = _import_with_ai(
        "docx", "Resume (DOCX)", text, provider, with_name=True, contact=contact
    )
    if table_cells:
        result.warnings.append(
            f"{table_cells} table cell(s) were not read. "
            "Add anything important from tables by form."
        )
    return result


def import_braindump(text: str, provider, *, contact: ContactInfo | None = None) -> ImportResult:
    """Import the candidate's own free-text notes.

    Notes have no contact header, so the caller must pass the stored ``contact``: its name,
    email, phone and links are removed before the AI call ("hi, rahul here", "kavya built the
    API"). Without a stored name the notes are kept (and private answers read by code) but
    nothing is sent to the AI.
    """
    if not isinstance(text, str):
        raise ImportFailed("Notes must be text.")
    return _import_with_ai(
        "braindump", "Brain dump", text, provider, with_name=False, contact=contact
    )
