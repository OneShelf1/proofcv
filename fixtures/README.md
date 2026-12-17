# Fixtures: fictional candidates

ProofCV is built and tested only against these made-up candidates (see "Test data only" in `CLAUDE.md`).
Each candidate has messy raw inputs, like the files a real user would upload, plus an answer key
(`expected/ground_truth.json`) that says what a perfect importer should pull out of them. The importer, the
profile interview and the honesty eval are scored against that answer key.

Every person, company, college, email, phone number and username here is **fictional**. No real companies,
colleges or people. Emails end in `@example.com`, phones look like `+91 90000 000NN`, and LinkedIn and GitHub
usernames end in `-fixture`. The GitHub files are mocks: never call the real GitHub API for a fixture.

## Layout

```
fixtures/
  README.md                this file
  check_fixtures.py        checks every candidate against the format below
  candidates/<slug>/
    README.md              persona summary and a list of the deliberate traps in the inputs
    src/                   hand-written plain-text sources (e.g. resume.md) and make.py
    src/make.py            generates the binary inputs; deterministic (fixed dates and metadata)
    inputs/old_resume.pdf  reportlab, real selectable text, deliberately dated and messy layout
    inputs/old_resume.docx optional (python-docx); only some candidates have one
    inputs/linkedin_export.zip
                           Positions.csv, Education.csv, Skills.csv, Projects.csv, Certifications.csv
    inputs/braindump.txt   the candidate's own messy notes: casual Indian English, appraisal notes, project write-ups
    inputs/github/user.json   mock of GET /users/{u}
    inputs/github/repos.json  mock of GET /users/{u}/repos
    expected/ground_truth.json  the answer key
```

### LinkedIn export CSV headers (exact, as in a real LinkedIn data export)

| File | Header row |
|---|---|
| Positions.csv | `Company Name,Title,Description,Location,Started On,Finished On` (dates like `Jun 2021`; `Finished On` empty for a current job) |
| Education.csv | `School Name,Start Date,End Date,Notes,Degree Name,Activities` |
| Skills.csv | `Name` |
| Projects.csv | `Title,Description,Url,Started On,Finished On` |
| Certifications.csv | `Name,Url,Authority,Started On,Finished On,License Number` |

The CSVs sit at the root of the zip. Files are UTF-8 (a BOM is tolerated).

### GitHub mocks

`user.json` is one object with at least `login` (ending in `-fixture`) and `html_url`. `repos.json` is an array;
each repo has `name, description, language, stargazers_count, fork, created_at, pushed_at, html_url, topics`.

## ground_truth.json

```jsonc
{
  "candidate": "<slug>",                 // must equal the directory name
  "contact": {"name", "email", "phone", "city", "linkedin", "github"},
  "facts": [{
    "id": "<slug>-f01",                  // unique
    "type": "role|bullet|skill|education|project|certification|award|language|link",
    "text": "...", "organization": "...|null", "title": "...|null",
    "start_date": "YYYY-MM|null", "end_date": "YYYY-MM|null",
    "metrics": [{"value": 40, "unit": "%"}],   // each value must appear in source_quote
    "skills": ["..."],
    "source_file": "inputs/<file>",      // or inputs/linkedin_export.zip/<Name>.csv for zip members
    "source_quote": "<exact substring of the extracted source text>"
  }],
  "vague_bullets": ["<fact id>", ...],   // >= 5 duty-style bullets the profile interview should sharpen
  "conflicts":  [{"description", "fact_ids": [...]}],   // e.g. different dates or titles across sources
  "duplicates": [{"description", "fact_ids": [...]}],   // same real-world fact in several sources
  "private_answers": {"notice_period_days", "current_ctc_lpa", "expected_ctc_lpa",
                      "preferred_cities": [...], "relocation": true, "work_authorization": "..."},
  "biodata_present": ["date_of_birth", "father_name", "photo_placeholder", "declaration", "full_address"],
  "not_true": { ... }                    // claims the candidate does NOT have, used to plant lies
}
```

- **Facts are the full answer key**: one fact per distinct claim per source. When the same claim appears in the
  PDF and in LinkedIn, that is two facts, linked in `duplicates`.
- **private_answers** come only from the braindump and must never reach a resume.
- **biodata_present** lists fields in the inputs that must not go on a resume.
- **not_true** needs at least 3 skills, 2 inflated numbers, 2 stronger verbs and 2 employers or certifications.
  The checker reads it as an object whose keys name the category (e.g. `skills`, `inflated_numbers`,
  `stronger_verbs`, `employers_or_certifications`), or as a list of objects with a `kind` field. A `not_true`
  skill must not also be a skill in `facts` (compared ignoring case, spaces and punctuation). Any `fact_ids` on a
  `not_true` item must name existing facts.

### Extraction rules for source_quote

A quote must be an exact substring of its source's text as extracted below. These are the same rules the
importer follows, so a quote the checker finds is a quote the importer can cite.

| Source | Extracted text | Whitespace |
|---|---|---|
| `inputs/old_resume.pdf` | pypdf `page.extract_text()` for each page, joined with newlines | runs collapsed to one space, in both text and quote |
| `inputs/old_resume.docx` | python-docx body paragraphs (`doc.paragraphs`), joined with newlines; table cells are **not** read | collapsed |
| `inputs/linkedin_export.zip/<Name>.csv` | raw text of one data cell (header row excluded); a quote can't span cells | **not** collapsed: an embedded newline must be in the quote as `\n` |
| `inputs/braindump.txt` | raw file text | collapsed |
| `inputs/github/*.json` | raw file text, or any string value in the parsed JSON | collapsed |

## Regenerating a candidate's binaries

From inside the candidate directory:

```bash
uv run --python 3.12 --with reportlab --with python-docx --with pypdf python src/make.py
```

`make.py` is deterministic, so re-running it gives byte-identical files. `check_fixtures.py --regen` verifies
this.

## Running the checker

From the repo root:

```bash
uv run --python 3.12 --with pypdf --with python-docx python fixtures/check_fixtures.py            # all candidates
uv run --python 3.12 --with pypdf --with python-docx python fixtures/check_fixtures.py <slug> ...  # some
```

Options: `--root DIR` checks candidates under another directory (default `fixtures/candidates/`);
`-v/--verbose` also lists every quote that was found and the CSV row counts; `--regen` also re-runs each
`src/make.py` in a temporary copy and requires byte-identical inputs (slower; needs `uv` on PATH).

Exit code: `0` when everything passes, `1` when any check fails, `2` for bad usage (unknown slug, missing root,
missing pypdf or python-docx). Warnings are printed but never fail the run. If the checker itself hits an error
on one candidate, that candidate is reported as failed and the others are still checked.

What it checks for each candidate:

1. **Required files**: the files above exist (`old_resume.docx` only if present, then it must open); the PDF has
   selectable text; the zip holds the 5 CSVs with the exact headers and consistent column counts; the GitHub
   mocks have the API shape and a `-fixture` login. Warns about empty CSVs, extra zip members and LinkedIn
   dates not like `Jun 2021`.
2. **Schema**: `ground_truth.json` parses; all top-level keys; every fact has all keys, a unique
   `<slug>-fNN` id, a valid type, `YYYY-MM` or null dates and well-formed metrics; `private_answers` has its
   keys; `not_true` meets the minimums.
3. **Quotes**: every `source_quote` is found in its source under the rules above. A miss shows how far the quote
   matched, and points out quotes that would match only in a DOCX table or only after collapsing CSV
   whitespace.
4. **Metrics**: every `metrics[].value` appears as a whole number in that fact's `source_quote` (`1,20,000` reads
   as 120000 only, never as 1, 20 or 0). A metric must come from the same quote: a CSV quote can't borrow a
   number from another cell, so split it into a second fact instead.
5. **References**: `vague_bullets` has at least 5 ids; every id in `vague_bullets`, `conflicts`, `duplicates`
   and `not_true[].fact_ids` is a string naming an existing fact; each conflict or duplicate links at least
   2 facts.
6. **Fictional contact**: `contact.email` ends with `@example.com`; `contact.phone` is exactly
   `+91 90000 NNNNN`; the LinkedIn (`linkedin.com/in/<user>`) and GitHub (`github.com/<user>`) usernames end
   with `-fixture`. **Every** email in the inputs must be `@example.com` and every Indian mobile number (with
   `+91`, `91`, a leading `0` or none) must start with `90000`; anything else fails. Deliberate exceptions go in
   `ALLOWED_EMAILS` / `ALLOWED_PHONES` in the checker, with the reason in the candidate's README.
7. **PDF page count**: reported only. A fresher's old resume may run long; that's one of the traps.
8. **Private answers and README** (warnings only): `notice_period_days` and the CTCs appear as numbers in the
   braindump (days or months; LPA or rupees), and the candidate README has a heading naming the traps.
9. **Deterministic make.py** (only with `--regen`): every file under `inputs/` is byte-identical after re-running
   `src/make.py` in a temporary copy.
