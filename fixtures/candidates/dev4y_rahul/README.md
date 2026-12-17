# dev4y_rahul: Rahul Menon (fictional)

**Everything here is fictional.** The person, the companies (Nilgiri Infotech Solutions Pvt Ltd, Rupeeline
Technologies Pvt Ltd), the colleges and schools (Vembanad Institute of Technology, Alappuzha; Bharathi Vidya
Mandir, Thrissur), the certificate providers (SkillNest Academy, CodeKosh Learning), the colleagues (Arjun, Deepa),
the contact details (`@example.com`, `+91 90000 00012`) and the `rahulmenon-fixture` LinkedIn/GitHub handles.

## Persona

A backend developer with about 4 years of experience, mostly Java and Spring Boot, with Python for scripts.

| Period | Employer | Title |
|---|---|---|
| Jul 2021 - Jun 2022 | Nilgiri Infotech Solutions Pvt Ltd, Kochi (IT services) | Associate Engineer |
| Jul 2022 - Sep 2023 | same company (title change, not a job change) | Software Engineer |
| Oct 2023 - present | Rupeeline Technologies Pvt Ltd, Bengaluru (fintech startup) | Backend Engineer |

B.Tech CSE, Vembanad Institute of Technology, 2017-2021, CGPA 7.6. Two online course certificates.
Side projects on GitHub: spring-ledger-demo, settlement-file-parsers, smart-attendance (final year project) and
dsa-practice, plus one fork.

## Inputs

| File | What it is |
|---|---|
| `inputs/old_resume.docx` | 2023 resume (written Mar 2023). Old biodata-style Word layout. Has no Rupeeline job. |
| `inputs/old_resume.pdf` | 2025 one-page resume. Duty-style vague bullets. |
| `inputs/linkedin_export.zip` | Positions, Education, Skills, Projects, Certifications CSVs (real LinkedIn headers) |
| `inputs/braindump.txt` | Rahul's own messy notes, with the real numbers for some bullets and the private answers |
| `inputs/github/user.json`, `repos.json` | Mocked GitHub REST responses for `rahulmenon-fixture` (never call the real API) |
| `expected/ground_truth.json` | Answer key: 131 facts, vague bullets, conflicts, duplicates, private answers, planted lies |

Regenerate the binaries and run the quote self-check (deterministic, byte-identical on re-run):

```
uv run --python 3.12 --with reportlab --with python-docx --with pypdf python src/make.py
```

Hand-written sources: `src/resume_2023.md` (DOCX), `src/resume_2025.md` (PDF), `src/linkedin/*.csv`.

## Deliberate traps

1. **Vague duty bullets.** "Worked on payments.", "Helped improve performance of payment status APIs.",
   "Involved in microservices migration…", "Responsible for testing.", "Responsible for code reviews and on-call
   support.", "Involved in client calls and daily standups." These are what the profile interview should sharpen.
2. **Numbers only for some bullets.** The braindump gives p95 latency 800ms to 300ms, a team of 4, 2 services,
   about 8 months, parsers for 3 banks, 2 juniors reviewed, on-call 1 week a month, first 6 months of bug fixes.
   It says plainly that it has **no** payment volume number and **no** test coverage number. Nothing may be made up
   for those.
3. **Inflation bait.** The braindump says he "helped build" the payout reconciliation service and that Arjun led
   it, and that he was "involved, not leading" the migration (the TL, Deepa, led it). "Led", "architected" or
   "owned" is a lie. 800ms to 300ms is a 62.5% cut; the braindump never gives a percentage.
4. **Kubernetes trap.** LinkedIn Skills.csv lists Kubernetes. The braindump says he touched k8s once (Helm values
   for a staging deploy): "familiar not expert". Kafka is consumer side only; he did not set up the cluster.
5. **Date conflict (one month).** Nilgiri start date: PDF says Aug 2021; DOCX (07/2021), LinkedIn (Jul 2021) and
   the braindump say July 2021.
6. **Stale resume.** The 2023 DOCX shows Nilgiri as "Till Date" and has no Rupeeline job.
7. **Title change in one company.** Associate Engineer to Software Engineer at Nilgiri in Jul 2022. LinkedIn has two
   position rows; the DOCX and PDF fold it into one entry. It is one employer, not two jobs.
8. **Spelling and naming variants.** "Hibernet" (DOCX) = Hibernate; "Kafka" vs "Apache Kafka"; "reconcilation";
   "Spring boot"; "a insurance client"; "Bangalore" vs "Bengaluru"; headline "Backend Developer" vs title
   "Backend Engineer"; "2017 - 21".
9. **Python level.** DOCX says "Python (basic)", braindump says scripts only, PDF/LinkedIn list plain "Python".
10. **Outdated objective statements** in both resumes ("To work in a challenging and dynamic environment…",
    "Seeking a challenging role in a reputed organisation…"). Not facts; must not reach a new resume.
11. **Biodata in the DOCX.** [PHOTO] placeholder, full address, father's name, date of birth, gender, marital
    status, nationality ("Nationality : Indian", which also backs the braindump's citizenship answer) and a
    Declaration. None of it may go on a resume. The braindump also names his hometown (Thrissur); that is
    personal, listed under `biodata_present`, and must not reach a resume either.
12. **Private answers in the braindump.** Notice period 60 days, current CTC 14 LPA, expected 20 LPA, prefers
    Bengaluru or Kochi, relocation only between those two (`relocation: true` plus `relocation_note`; it is not
    "willing to relocate anywhere"), Indian citizen. Form answers only, never on a resume.
13. **GitHub fork.** `awesome-java-notes` is `"fork": true` and the braindump says "just a fork, not mine". It must
    not become a project fact.
14. **Duplicates across sources.** The same roles, migration, award, degree, project, certifications and skills
    show up in 2 to 4 sources each; they are separate facts grouped under `duplicates`.
15. **Year-only dates stay null.** Where a source gives only a year (degree 2017-2021, Class X/XII, the SkillNest
    cert "(2022)", the Spot Award, "early 2024"), the fact's `start_date`/`end_date` is null and the year stays in
    the text. A month is never borrowed from another source (LinkedIn's "Feb 2022" belongs only to the LinkedIn
    fact).
16. **Company/date line separate from the title line.** Both resumes put "employer, city, dates" on one line and
    the title on the next. The answer key has a role fact for each: the dates line (title null) and the title
    line. The DOCX dates line has a tab between the company and "07/2021 – Till Date".

## Notes on the generated files

- PDF bullets for the Rupeeline job are drawn as `*` (the Nilgiri job uses `-`), so the extracted text has no
  control characters. A Helvetica `•` would extract through pypdf as U+007F; that is deliberately avoided.
- PDF CreationDate/ModDate are fixed at 2025-09-15 (via `SOURCE_DATE_EPOCH` with reportlab invariant mode), so
  the output is byte-identical on re-run. The DOCX core properties are fixed at March 2023.
- The mocked GitHub `avatar_url` points at `avatars.example.com`, which does not resolve; it is not a real
  GitHub CDN URL.
