# gcc_manager_meera: Meera Iyer (fictional)

Everything here is made up: the person, the employers, the college, the school, the certification bodies,
the GitHub account and every number. Contact details use `@example.com`, `+91 90000 000NN` and `-fixture` usernames.

## Persona

Meera Iyer is an Engineering Manager at the Hyderabad Global Capability Centre (GCC) of a fictional US bank.
She has about 12.5 years in IT (Jul 2014 to Dec 2026; she writes "10+ yrs"), with three employers:

| Employer (fictional) | Where | Dates | Titles |
|---|---|---|---|
| Tungabhadra Infosystems Ltd (Indian IT services major) | Chennai | Jul 2014 - Jun 2018 | Software Developer, Sr. Software Developer (Apr 2016), Technical Lead (Apr 2017) |
| Tarangini Cloudworks Pvt. Ltd. (product company, payroll SaaS "PayTarang") | Bengaluru | Jul 2018 - Apr 2021 | Senior Software Engineer |
| Halcyon Ridge Technology Centre India Pvt. Ltd. (GCC of Halcyon Ridge Bancorp, USA) | Hyderabad | Jun 2021 - present | Engineering Manager: 1 team of 8 until Mar 2023, then 2 teams / 11 people from Apr 2023 |

Education: B.E. Computer Science, Adyar Valley College of Engineering, Chennai (2010 - 2014, CGPA 8.1); HSC 2010 and
SSLC 2008 from Sri Vaigai Vidyodaya Matric. Hr. Sec. School, Chennai.

Certifications: Certified Project Leadership Professional (CPLP), Project Leadership Institute International
(a PMP-style certification, issued Mar 2020, exam Dec 2019); Certified Cloud Solutions Architect - Professional,
Nimbus Cloud Academy (issued Dec 2021, **expired Dec 2024**).

Private job-search answers (braindump only): notice 90 days, current CTC 48 LPA, expected 60 LPA, Hyderabad only,
no relocation, Indian citizen with no foreign work visa, no notice buyout, targeting Sr EM / Associate Director roles in GCCs.

## Files

| File | What it is |
|---|---|
| `src/resume.md` | Hand-written source of the old resume (tiny markup, see `src/make.py`) |
| `src/linkedin/*.csv` | Hand-written LinkedIn export CSVs with the real export headers |
| `src/make.py` | Renders `inputs/old_resume.pdf` (reportlab, invariant mode) and zips `inputs/linkedin_export.zip` (fixed timestamps), rebuilds `expected/ground_truth.json`, then checks every `source_quote` |
| `src/build_ground_truth.py` | The answer key as code: **edit this, not the JSON** (make.py regenerates the JSON from it). New facts go at the end so existing ids stay stable |
| `inputs/old_resume.pdf` | 3-page "CURRICULUM VITAE" dated 15/03/2022, real selectable text; pages break by themselves (no forced breaks) |
| `inputs/linkedin_export.zip` | Positions, Education, Skills, Projects, Certifications CSVs |
| `inputs/braindump.txt` | Her own messy notes: appraisal notes FY 2022-23 to FY 2025-26, project notes, job-search answers |
| `inputs/github/user.json`, `repos.json` | Mocked `GET /users/meera-iyer-fixture` and `/repos` responses (never call the real API) |
| `expected/ground_truth.json` | Generated answer key: 158 facts, 22 vague bullets, 6 conflicts, 36 duplicate groups, private answers, biodata, planted-lie list |

No DOCX for this candidate.

Regenerate (deterministic, same bytes every run):

```
cd fixtures/candidates/gcc_manager_meera
uv run --python 3.12 --with reportlab --with python-docx --with pypdf python src/make.py
```

Ground-truth conventions:
- One fact per distinct claim per source (the same claim in several sources is several facts, grouped in
  `duplicates`). A fact may sit in more than one duplicate group when it states several things (e.g. the summary
  line "Strong experience in Java, J2EE, Spring Boot and Microservices").
- Year-only dates (education years, "2019", "Q3 2016", "2014-2018") are `null` in `start_date`/`end_date`, with
  the year kept in `text`. (dev4y_rahul fills year-only education dates with inferred months; the lead may align.)
- Every braindump bullet under an "FY yyyy-yy" heading gets that FY range (Apr - Mar).
- Every non-fork GitHub repo gets `start_date` from `created_at` and `end_date` from `pushed_at`.
- `organization` uses one canonical name per employer.
- Snapshot cells "Current Location : Hyderabad" (= `contact.city`) and "Last Updated : March 2022" (document date)
  are not career claims and have no fact.
- `private_answers` carries two extra braindump-only keys: `notice_buyout` and `target_roles`.
- `not_true` is a list of `{kind, claim, why}`; "Director of Engineering" has kind `title` (an inflated title).

## Deliberate traps

1. **Too long:** the old resume is 3 pages; she is experienced, so the limit is 2. The length is real: an old-Word
   style (10pt, wide line spacing), Environment lines per role, an academic project, extra-curriculars, strengths,
   hobbies and the biodata block flow onto page 3 with no forced page breaks.
2. **Fake two-column layout:** the skills block and the personal-details block put two "columns" on one text line
   using x offsets, so extraction gives lines like `Languages : Java, J2EE, SQL, Python (basic) Total Exp. : 7.8 Yrs`.
   The section heading `TECHNICAL SKILLS                                   SNAPSHOT` is a column header made of spaces.
   The SNAPSHOT column carries its own facts (`Total Exp. : 7.8 Yrs`, `Current Role : Engineering Manager`,
   `Domain : BFSI, Insurance, HRTech`, `Certifications : CPLP, NCA-CSA`, `Team Size : 8`).
   The education table does the same (`... Chennai 2010 - 2014 / 8.1 CGPA`).
3. **Team of 8 vs 11, both true at different dates:** the resume (dated March 2022) says "a team of 8 engineers
   ... (as on Mar 2022)" and the undated snapshot cell "Team Size : 8" (the harder case); the braindump says 1 team of 8 from Jun 2021 until Mar 2023, then
   2 teams / 11 people (6 + 5) from Apr 2023. A current resume must say 11; 8 is only valid with its dates.
4. **Stale total experience:** "7.8 years" / "Total Exp. : 7.8 Yrs" was true in March 2022 only.
5. **Biodata that must not reach a resume:** photo placeholder box, present address (full, with PIN) and permanent
   address, date of birth, gender, marital status (Married), nationality, the "DECLARATION" with place/date and
   signature line, an outdated generic career objective, hobbies, and (braindump) family details ("kids school +
   in-laws here"). The addresses, school and trust names are invented.
6. **Private answers:** notice period (no buyout), current/expected CTC, city preference, relocation, visa status
   and target roles appear
   only in the braindump under "NOT for cv". They must never appear on a resume.
7. **Date conflicts:** Tungabhadra end date is May 2018 on the resume but Jun 2018 on LinkedIn and in the braindump
   (relieving letter 08-Jun-2018). CPLP is "2019" on the resume, "Mar 2020" on LinkedIn (exam Dec 2019, issued Mar 2020).
8. **Title conflict:** the resume has Software Developer then Sr. Software Developer at Tungabhadra; LinkedIn has a single
   "Software Engineer" row for Jul 2014 - Mar 2017.
9. **Expired certification:** the cloud architect certification expired Dec 2024 (LinkedIn `Finished On`, braindump
   "EXPIRED"), but the resume lists it with no expiry. It must not be shown as current.
10. **Inflation bait:** "the full engine rewrite was led by our architect Ravi, not me" (she rewrote one module with
    2 others). The resume's "Lead a team of 5 developers" is a typo for "Led" and covers only her Technical Lead
    period (Apr 2017 - Jun 2018). "Responsible for delivery" of the recon platform does not mean she architected it.
11. **Metrics mixed with vague claims:** appraisal notes carry INR crore savings (2.4 and 1.1 per year), attrition
    (7% vs 18%), hiring (9 hired, ~140 screened, 60+ interviews), P1s (11 to 3 per quarter), MTTR (4 hrs to 50 mins),
    next to "drove lot of improvements in team culture", "team velocity improved a lot", "worked on modernisation
    of payments". Resume bullets are duty-style ("Responsible for ...", "Involved in ...", "Worked on ...").
12. **Mixed date formats:** `06/2021 - Till Date`, `Jul'18 - Apr'21`, `July 2014 to May 2018`, `Apr 2017 - May 2018`,
    `Jun 2021` (LinkedIn), `08-Jun-2018`, `FY 2023-24`.
13. **Typos and abbreviations:** "Hyderbad", "Recieved", "Lead" for "Led", "HRB", "TIS", "TL", "Engg", "mgmt", "recon".
14. **Company name variants:** "Halcyon Ridge Technology Centre India Pvt. Ltd." / "Halcyon Ridge Technology Centre" /
    "HRB (Halcyon Ridge) GCC"; "Tarangini Cloudworks Pvt. Ltd., Bangalore" / "Tarangini Cloudworks" (Bengaluru).
15. **GitHub fork:** `awesome-engineering-leadership` is a fork (`"fork": true`) and is not her work; only the three
    non-fork repos are projects.
16. **Skills she does not have:** the braindump says no Kubernetes hands-on, no Go, no frontend; Python is basic only.
