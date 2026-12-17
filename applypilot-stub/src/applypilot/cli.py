"""Command line: ``applypilot draft --job-id jp_xxx``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .citations import CitationError
from .client import HonestyCheckFailed, JobUnavailable, ProofCVError
from .draft import (
    AUDIENCES,
    DEFAULT_OUT_DIR,
    ConfigError,
    DraftWrittenWithWarnings,
    Settings,
    run_draft,
)
from .jobpulse import JobPulseError

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_CONFIG = 2
EXIT_HONESTY = 3
EXIT_JOB_UNAVAILABLE = 4
EXIT_SUGGESTION_FAILED = 5


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="applypilot", description="ApplyPilot stub: drafts applications from ProofCV."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    draft = sub.add_parser("draft", help="draft an application for one JobPulse job")
    draft.add_argument("--job-id", required=True, help="JobPulse job id, e.g. jp_backend-go")
    draft.add_argument(
        "--audience",
        choices=AUDIENCES,
        default=None,
        help=(
            "override the audience; by default it is the JobPulse job's company.type "
            "(needs JOBPULSE_BASE_URL and JOBPULSE_API_KEY)"
        ),
    )
    draft.add_argument("--max-pages", type=int, choices=(1, 2), default=1)
    draft.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"where drafts go (default: {DEFAULT_OUT_DIR}, which git ignores)",
    )
    draft.add_argument(
        "--force",
        action="store_true",
        help="draft again for a job that already has a draft; the old one moves to history/",
    )
    return parser


def _err(message: str) -> None:
    print(message, file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = Settings.from_env()
        run_draft(
            args.job_id,
            audience=args.audience,
            max_pages=args.max_pages,
            settings=settings,
            out_dir=args.out_dir,
            force=args.force,
        )
    except ConfigError as exc:
        _err(f"Configuration error: {exc}")
        return EXIT_CONFIG
    except HonestyCheckFailed as exc:
        _err("ProofCV refused to make this resume: the honesty check failed.")
        _err("Honesty report:")
        _err(json.dumps(exc.honesty_report, indent=2, ensure_ascii=False))
        _err("Nothing was drafted.")
        return EXIT_HONESTY
    except JobUnavailable as exc:
        _err(str(exc))
        _err("Nothing was drafted.")
        return EXIT_JOB_UNAVAILABLE
    except CitationError as exc:
        _err(str(exc))
        _err("The cover letter was not saved.")
        return EXIT_ERROR
    except JobPulseError as exc:
        _err(f"JobPulse error: {exc}")
        return EXIT_ERROR
    except DraftWrittenWithWarnings as exc:
        _err(f"Warning: {exc}")
        return EXIT_SUGGESTION_FAILED
    except ProofCVError as exc:
        _err(f"ProofCV error: {exc}")
        return EXIT_ERROR
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
