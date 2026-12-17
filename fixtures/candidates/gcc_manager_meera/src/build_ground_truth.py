"""Build expected/ground_truth.json for gcc_manager_meera (the answer key).

This script is the source of truth for the ground truth: edit it, not the JSON. src/make.py runs it after
regenerating the binary inputs, then checks every source_quote. It can also run on its own:

    python src/build_ground_truth.py [out.json]

Fact ids are assigned in order, so new facts are appended at the end to keep existing ids stable.
Conventions: year-only dates ("2010 - 2014", "2019", "Q3 2016") are null in start_date/end_date, with the
year kept in text. Every bullet under a braindump "FY yyyy-yy" heading gets that FY range (Apr - Mar).
Every non-fork GitHub repo gets start_date from created_at and end_date from pushed_at.
"""

import json
import sys
from pathlib import Path

DEFAULT_OUT = Path(__file__).resolve().parent.parent / "expected" / "ground_truth.json"
SLUG = "gcc_manager_meera"
R = "inputs/old_resume.pdf"
Z = "inputs/linkedin_export.zip/"
P, E, S, J, C = (Z + n for n in ("Positions.csv", "Education.csv", "Skills.csv", "Projects.csv", "Certifications.csv"))
B = "inputs/braindump.txt"
GU, GR = "inputs/github/user.json", "inputs/github/repos.json"

HAL = "Halcyon Ridge Technology Centre"
TAR = "Tarangini Cloudworks"
TIS = "Tungabhadra Infosystems Ltd"
COL = "Adyar Valley College of Engineering"
SCH = "Sri Vaigai Vidyodaya Matric. Hr. Sec. School"

facts = []
key_to_id = {}


def f(key, type_, text, sf, quote, org=None, title=None, sd=None, ed=None, metrics=(), skills=()):
    fid = f"{SLUG}-f{len(facts) + 1:02d}"
    assert key not in key_to_id, key
    key_to_id[key] = fid
    facts.append({
        "id": fid, "type": type_, "text": text, "organization": org, "title": title,
        "start_date": sd, "end_date": ed,
        "metrics": [{"value": v, "unit": u} for v, u in metrics],
        "skills": list(skills), "source_file": sf, "source_quote": quote,
    })


def m(*pairs):
    return list(pairs)


# ============================================================ old resume PDF (March 2022)
f("r_link_li", "link", "LinkedIn profile linkedin.com/in/meera-iyer-fixture", R, "linkedin.com/in/meera-iyer-fixture")
f("r_sum_exp", "bullet", "7.8 years of IT experience in design, development and delivery of enterprise applications (as of March 2022)",
  R, "7.8 years of experience in IT industry in design, development and delivery of enterprise applications.",
  metrics=m((7.8, "years")))
f("r_sum_domain", "bullet", "Exposure to Banking, Insurance and HR/Payroll domains", R,
  "Good exposure to Banking, Insurance and HR/Payroll domains.")
f("r_sum_comm", "bullet", "Excellent communication and interpersonal skills, good team player", R,
  "Excellent communication and interpersonal skills, good team player.")

for key, name, quote in [
    ("r_sk_java", "Java", "Languages : Java"),
    ("r_sk_j2ee", "J2EE", "Java, J2EE"),
    ("r_sk_sql", "SQL", "J2EE, SQL"),
    ("r_sk_python", "Python (basic)", "Python (basic)"),
    ("r_sk_spring", "Spring", "Frameworks : Spring"),
    ("r_sk_boot", "Spring Boot", "Spring, Spring Boot"),
    ("r_sk_hibernate", "Hibernate", "Hibernate"),
    ("r_sk_oracle", "Oracle 11g", "Oracle 11g"),
    ("r_sk_mysql", "MySQL", "Oracle 11g, MySQL"),
    ("r_sk_pg", "PostgreSQL", "MySQL, PostgreSQL"),
    ("r_sk_kafka", "Kafka", "Messaging : Kafka"),
    ("r_sk_ibmmq", "IBM MQ", "Kafka, IBM MQ"),
    ("r_sk_jenkins", "Jenkins", "Tools : Jenkins"),
    ("r_sk_git", "Git", "Jenkins, Git"),
    ("r_sk_jira", "JIRA", "Git, JIRA"),
    ("r_sk_maven", "Maven", "JIRA, Maven"),
    ("r_sk_sonar", "SonarQube", "Maven, SonarQube"),
    ("r_sk_aws", "AWS (EC2, S3, Lambda)", "AWS (EC2, S3, Lambda)"),
    ("r_sk_agile", "Agile / Scrum", "Methodology : Agile / Scrum"),
    ("r_sk_micro", "Microservices", "Spring Boot and Microservices"),
]:
    f(key, "skill", name, R, quote, skills=[name])

# Halcyon Ridge (resume)
f("r_role_hal", "role", "Engineering Manager, Halcyon Ridge Technology Centre India Pvt. Ltd. (GCC of Halcyon Ridge Bancorp, USA), Hyderabad, 06/2021 - present",
  R, "Halcyon Ridge Technology Centre India Pvt. Ltd., Hyderabad 06/2021 - Till Date",
  org=HAL, title="Engineering Manager", sd="2021-06")
f("r_hal_team8", "bullet", "Managing a team of 8 engineers for the Payments Platform (as on Mar 2022)", R,
  "Managing a team of 8 engineers for Payments Platform (as on Mar 2022).",
  org=HAL, title="Engineering Manager", metrics=m((8, "engineers")))
f("r_hal_delivery", "bullet", "Responsible for delivery of the payments reconciliation platform", R,
  "Responsible for delivery of payments reconciliation platform.", org=HAL, title="Engineering Manager")
f("r_hal_stake", "bullet", "Handling stakeholder communication with US counterparts", R,
  "Handling stakeholder communication with US counterparts.", org=HAL, title="Engineering Manager")
f("r_hal_hiring", "bullet", "Involved in hiring and performance appraisals", R,
  "Involved in hiring and performance appraisals.", org=HAL, title="Engineering Manager")
f("r_hal_migr", "bullet", "Worked on migration of reconciliation batch jobs from Autosys to AWS", R,
  "Worked on migration of reconciliation batch jobs from Autosys to AWS.", org=HAL, title="Engineering Manager",
  skills=["Autosys", "AWS"])

# Tarangini (resume)
f("r_role_tar", "role", "Senior Software Engineer, Tarangini Cloudworks Pvt. Ltd., Bangalore, Jul 2018 - Apr 2021", R,
  "Tarangini Cloudworks Pvt. Ltd., Bangalore Jul'18 - Apr'21", org=TAR, title="Senior Software Engineer",
  sd="2018-07", ed="2021-04")
f("r_tar_payroll", "bullet", "Worked on the payroll processing module of PayTarang", R,
  "Worked on payroll processing module of PayTarang.", org=TAR, title="Senior Software Engineer")
f("r_tar_perf", "bullet", "Improved performance of the payroll engine", R,
  "Improved performance of the payroll engine.", org=TAR, title="Senior Software Engineer")
f("r_tar_apis", "bullet", "Developed REST APIs using Spring Boot for statutory compliance reports (PF, ESI, TDS)", R,
  "Developed REST APIs using Spring Boot for statutory compliance reports (PF, ESI, TDS).",
  org=TAR, title="Senior Software Engineer", skills=["Spring Boot", "REST APIs"])
f("r_tar_review", "bullet", "Responsible for code reviews and mentoring juniors", R,
  "Responsible for code reviews and mentoring juniors.", org=TAR, title="Senior Software Engineer")
f("r_tar_kafka", "bullet", "Integrated Kafka for event-driven salary disbursement notifications", R,
  "Integrated Kafka for event driven salary disbursement notifications.", org=TAR, title="Senior Software Engineer",
  skills=["Kafka"])

# Tungabhadra (resume)
f("r_role_tis_tl", "role", "Technical Lead, Tungabhadra Infosystems Ltd., Chennai, Apr 2017 - May 2018", R,
  "Technical Lead (Apr 2017 - May 2018)", org=TIS, title="Technical Lead", sd="2017-04", ed="2018-05")
f("r_role_tis_ssd", "role", "Sr. Software Developer, Tungabhadra Infosystems Ltd., Chennai, Apr 2016 - Mar 2017", R,
  "Sr. Software Developer (Apr 2016 - Mar 2017)", org=TIS, title="Sr. Software Developer", sd="2016-04", ed="2017-03")
f("r_role_tis_sd", "role", "Software Developer, Tungabhadra Infosystems Ltd., Chennai, Jul 2014 - Mar 2016", R,
  "Software Developer (Jul 2014 - Mar 2016)", org=TIS, title="Software Developer", sd="2014-07", ed="2016-03")
f("r_tis_pas", "bullet", "Worked on a Policy Administration System for a UK-based insurance client using Java, J2EE and Oracle", R,
  "Worked on Policy Administration System using Java, J2EE and Oracle.", org=TIS, skills=["Java", "J2EE", "Oracle"])
f("r_tis_team5", "bullet", "Led a team of 5 developers for the policy renewal module", R,
  "Lead a team of 5 developers for the policy renewal module.", org=TIS, title="Technical Lead",
  metrics=m((5, "developers")))
f("r_tis_testing", "bullet", "Responsible for testing and deployment", R,
  "Responsible for testing and deployment.", org=TIS)
f("r_tis_client", "bullet", "Handled client communication during onsite-offshore calls", R,
  "Handled client communication during onsite-offshore calls.", org=TIS)
f("r_award_star", "award", "Star Performer award, Q3 2016, Tungabhadra Infosystems", R,
  "Recieved Star Performer award in Q3 2016.", org=TIS)

# Education (resume) - year-only dates are recorded as null; the years stay in text
f("r_edu_be", "education", "B.E. (Computer Science & Engg.), Adyar Valley College of Engineering, Chennai, 2010 - 2014, 8.1 CGPA", R,
  "B.E. (Computer Science & Engg.), Adyar Valley College of Engineering, Chennai 2010 - 2014 / 8.1 CGPA",
  org=COL, title="B.E. (Computer Science & Engg.)", metrics=m((8.1, "CGPA")))
f("r_edu_hsc", "education", "HSC (XII), Sri Vaigai Vidyodaya Matric. Hr. Sec. School, Chennai, 2010, 91.4%", R,
  "HSC (XII), Sri Vaigai Vidyodaya Matric. Hr. Sec. School, Chennai 2010 / 91.4%",
  org=SCH, title="HSC (XII)", metrics=m((91.4, "%")))
f("r_edu_sslc", "education", "SSLC (X), Sri Vaigai Vidyodaya Matric. Hr. Sec. School, Chennai, 2008, 93.2%", R,
  "SSLC (X), Sri Vaigai Vidyodaya Matric. Hr. Sec. School, Chennai 2008 / 93.2%",
  org=SCH, title="SSLC (X)", metrics=m((93.2, "%")))

# Certifications (resume)
f("r_cert_cplp", "certification", "Certified Project Leadership Professional (CPLP), Project Leadership Institute International, 2019", R,
  "Certified Project Leadership Professional (CPLP) - Project Leadership Institute International, 2019",
  org="Project Leadership Institute International", title="Certified Project Leadership Professional (CPLP)")
f("r_cert_nca", "certification", "Certified Cloud Solutions Architect - Professional (NCA-CSA), Nimbus Cloud Academy, Dec 2021", R,
  "Certified Cloud Solutions Architect - Professional (NCA-CSA), Nimbus Cloud Academy, Dec 2021",
  org="Nimbus Cloud Academy", title="Certified Cloud Solutions Architect - Professional", sd="2021-12")

# Languages (resume)
for key, lang, quote in [("r_lang_en", "English", "Languages Known : English"), ("r_lang_ta", "Tamil", "English, Tamil"),
                         ("r_lang_te", "Telugu", "Tamil, Telugu"), ("r_lang_hi", "Hindi", "Telugu, Hindi")]:
    f(key, "language", lang, R, quote)

# ============================================================ LinkedIn Positions.csv
f("p_role_hal", "role", "Engineering Manager, Halcyon Ridge Technology Centre, Hyderabad, Jun 2021 - present", P,
  "Halcyon Ridge Technology Centre", org=HAL, title="Engineering Manager", sd="2021-06")
f("p_hal_teams", "bullet", "Leading the payments platform and alerts engineering teams at the Hyderabad GCC of Halcyon Ridge Bancorp", P,
  "Leading the payments platform and alerts engineering teams at the Hyderabad GCC of Halcyon Ridge Bancorp.",
  org=HAL, title="Engineering Manager")
f("p_hal_duties", "bullet", "Hiring, delivery, people management", P,
  "Hiring, delivery, people management.", org=HAL, title="Engineering Manager")
f("p_role_tar", "role", "Senior Software Engineer, Tarangini Cloudworks, Bengaluru, Jul 2018 - Apr 2021", P,
  "Tarangini Cloudworks", org=TAR, title="Senior Software Engineer", sd="2018-07", ed="2021-04")
f("p_tar_engine", "bullet", "Worked on the payroll engine of PayTarang (300+ corporate customers) using Java, Spring Boot, Kafka and PostgreSQL", P,
  "Worked on the payroll engine of PayTarang (300+ corporate customers) using Java, Spring Boot, Kafka and PostgreSQL.",
  org=TAR, title="Senior Software Engineer", metrics=m((300, "corporate customers")),
  skills=["Java", "Spring Boot", "Kafka", "PostgreSQL"])
f("p_role_tis_tl", "role", "Technical Lead, Tungabhadra Infosystems Ltd, Chennai, Apr 2017 - Jun 2018", P,
  "Technical Lead", org=TIS, title="Technical Lead", sd="2017-04", ed="2018-06")
f("p_tis_tl_desc", "bullet", "Tech lead for policy admin modernisation for a UK insurance client", P,
  "Tech lead for policy admin modernisation for a UK insurance client.", org=TIS, title="Technical Lead")
f("p_role_tis_se", "role", "Software Engineer, Tungabhadra Infosystems Ltd, Chennai, Jul 2014 - Mar 2017", P,
  "Software Engineer", org=TIS, title="Software Engineer", sd="2014-07", ed="2017-03")
f("p_tis_se_stack", "bullet", "Java/J2EE development and Oracle PL/SQL", P,
  "Java/J2EE development and Oracle PL/SQL.", org=TIS, title="Software Engineer",
  skills=["Java", "J2EE", "Oracle PL/SQL"])
f("p_tis_se_payments", "bullet", "Worked on the payments module of the policy admin system", P,
  "Worked on payments module of policy admin system.", org=TIS, title="Software Engineer")

# ============================================================ LinkedIn Education.csv
f("e_edu_be", "education", "Bachelor of Engineering - BE, Computer Science, Adyar Valley College of Engineering, 2010 - 2014", E,
  "Bachelor of Engineering - BE, Computer Science", org=COL, title="Bachelor of Engineering - BE, Computer Science")
f("e_edu_club", "bullet", "Secretary, Coding Club (Adyar Valley College of Engineering)", E,
  "Secretary, Coding Club", org=COL)

# ============================================================ LinkedIn Skills.csv
for key, name in [("s_java", "Java"), ("s_boot", "Spring Boot"), ("s_micro", "Microservices"), ("s_kafka", "Apache Kafka"),
                  ("s_aws", "Amazon Web Services (AWS)"), ("s_pg", "PostgreSQL"), ("s_oracle", "Oracle Database"),
                  ("s_jenkins", "Jenkins"), ("s_agile", "Agile Methodologies"), ("s_people", "People Management"),
                  ("s_lead", "Team Leadership"), ("s_stake", "Stakeholder Management"), ("s_recruit", "Recruiting"),
                  ("s_pm", "Project Management")]:
    f(key, "skill", name, S, name, skills=[name])

# ============================================================ LinkedIn Projects.csv
f("j_recon", "project", "Payments Reconciliation Platform (Halcyon Ridge GCC): cloud based reconciliation for card and ACH payments; her team moved 23 nightly batch jobs from Autosys to AWS Step Functions",
  J, "Cloud based reconciliation for card and ACH payments at the Halcyon Ridge GCC. My team moved 23 nightly batch jobs from Autosys to AWS Step Functions.",
  org=HAL, title="Payments Reconciliation Platform", sd="2021-09", ed="2023-03",
  metrics=m((23, "nightly batch jobs")), skills=["Autosys", "AWS Step Functions"])
f("j_tax", "project", "PayTarang tax engine rewrite: rewrote the income tax calculation module with 2 other engineers; payroll run time down from 6 hours to 40 minutes for ~2 lakh employees",
  J, "Rewrote the income tax calculation module of PayTarang payroll with 2 other engineers. Payroll run time came down from 6 hours to 40 minutes for ~2 lakh employees.",
  org=TAR, title="PayTarang tax engine rewrite", sd="2019-01", ed="2019-12",
  metrics=m((2, "other engineers"), (6, "hours (before)"), (40, "minutes (after)"), (2, "lakh employees")))
f("j_pas", "project", "Policy Admin Modernisation: migration of a UK insurer's policy admin system from green-screen mainframe to a Java web application",
  J, "Migration of a UK insurer's policy admin system from green-screen mainframe to a Java web application.",
  org=TIS, title="Policy Admin Modernisation", sd="2016-01", ed="2018-06", skills=["Java"])

# ============================================================ LinkedIn Certifications.csv
f("c_cplp", "certification", "Certified Project Leadership Professional (CPLP), Project Leadership Institute International, issued Mar 2020, no expiry, licence CPLP-2020-48213",
  C, "Certified Project Leadership Professional (CPLP)", org="Project Leadership Institute International",
  title="Certified Project Leadership Professional (CPLP)", sd="2020-03")
f("c_nca", "certification", "Certified Cloud Solutions Architect - Professional, Nimbus Cloud Academy, issued Dec 2021, expired Dec 2024, licence NCA-CSA-77310",
  C, "Certified Cloud Solutions Architect - Professional", org="Nimbus Cloud Academy",
  title="Certified Cloud Solutions Architect - Professional", sd="2021-12", ed="2024-12")

# ============================================================ braindump.txt
f("b_total_exp", "bullet", "10+ years of total experience (as of the braindump, 2026)", B,
  "total exp is 10+ yrs now", metrics=m((10, "years (10+)")))
f("b_role_hal", "role", "Engineering Manager, Halcyon Ridge (HRB) GCC, Hyderabad, Jun 2021 - present", B,
  "joined Jun 2021 as Engineering Manager.", org=HAL, title="Engineering Manager", sd="2021-06")
f("b_hal_team8", "bullet", "From Jun 2021 to Mar 2023 managed 1 team of 8 engineers (payments platform)", B,
  "when I joined it was 1 team, 8 engineers, payments platform.", org=HAL, title="Engineering Manager",
  sd="2021-06", ed="2023-03", metrics=m((1, "team"), (8, "engineers")))
f("b_hal_team11", "bullet", "Since the April 2023 reorg manages 2 teams, 11 people total (6 in payments platform + 5 in alerts & notifications)", B,
  "from Apr 2023 its 2 teams, 11 people total (6 in payments platform + 5 in alerts)", org=HAL, title="Engineering Manager",
  sd="2023-04", metrics=m((2, "teams"), (11, "people"), (6, "people in payments platform"), (5, "people in alerts")))
f("b_hal_reports", "bullet", "Reports to the Director of Engineering based in Charlotte (US)", B,
  "reporting to Director of Engg sitting in Charlotte (US)", org=HAL, title="Engineering Manager")
f("b_award_fy23", "award", "Appraisal rating Exceeds, FY 2022-23 (Halcyon Ridge)", B,
  "FY 2022-23 (rating: Exceeds)", org=HAL, sd="2022-04", ed="2023-03")
f("b_recon", "bullet", "Reconciliation platform went live Mar 2023; moved 23 nightly batch jobs from Autosys to AWS Step Functions", B,
  "recon platform went live Mar 2023. moved 23 nightly batch jobs from Autosys to AWS Step Functions",
  org=HAL, title="Engineering Manager", sd="2022-04", ed="2023-03", metrics=m((23, "nightly batch jobs")),
  skills=["Autosys", "AWS Step Functions"])
f("b_infra_saving", "bullet", "Decommissioned the old reconciliation servers, saving approx INR 2.4 crore per year in infra cost (finance team number)", B,
  "decommissioned the old recon servers -> infra cost saving approx INR 2.4 crore per year (finance team number)",
  org=HAL, title="Engineering Manager", sd="2022-04", ed="2023-03", metrics=m((2.4, "INR crore per year")))
f("b_culture", "bullet", "Drove improvements in team culture and ownership", B,
  "drove lot of improvements in team culture and ownership", org=HAL, title="Engineering Manager",
  sd="2022-04", ed="2023-03")
f("b_escalations", "bullet", "Handled multiple escalations from the US business", B,
  "handled multiple escalations from US business", org=HAL, title="Engineering Manager",
  sd="2022-04", ed="2023-03")
f("b_award_fy24", "award", "Appraisal rating Exceeds, FY 2023-24 (Halcyon Ridge)", B,
  "FY 2023-24 (rating: Exceeds)", org=HAL, sd="2023-04", ed="2024-03")
f("b_hiring", "bullet", "Hired 9 engineers in FY 2023-24; screened approx 140 profiles and took 60+ interviews", B,
  "hired 9 engineers in the year, screened approx 140 profiles, took 60+ interviews myself",
  org=HAL, title="Engineering Manager", sd="2023-04", ed="2024-03",
  metrics=m((9, "engineers hired"), (140, "profiles screened"), (60, "interviews (60+)")))
f("b_attrition", "bullet", "Attrition in her teams 7% vs Hyderabad site average 18% (FY 2023-24)", B,
  "attrition in my teams 7% vs Hyderabad site avg 18%", org=HAL, title="Engineering Manager",
  sd="2023-04", ed="2024-03", metrics=m((7, "% attrition"), (18, "% site average attrition")))
f("b_mq_kafka", "bullet", "Moved notifications off the commercial MQ to Kafka, saving INR 1.1 crore per year in licences", B,
  "moved notifications off the commercial MQ to Kafka, licence saving INR 1.1 crore/yr",
  org=HAL, title="Engineering Manager", sd="2023-04", ed="2024-03", metrics=m((1.1, "INR crore per year")),
  skills=["Kafka"])
f("b_stake", "bullet", "Improved stakeholder management with US partners", B,
  "improved stakeholder mgmt with US partners", org=HAL, title="Engineering Manager",
  sd="2023-04", ed="2024-03")
f("b_p1", "bullet", "P1 incidents on the payments platform down from 11 per quarter to 3 per quarter (FY 2024-25)", B,
  "P1 incidents down from 11 per quarter to 3 per quarter (payments platform)", org=HAL, title="Engineering Manager",
  sd="2024-04", ed="2025-03", metrics=m((11, "P1 incidents per quarter (before)"), (3, "P1 incidents per quarter (after)")))
f("b_release", "bullet", "Release cadence moved from monthly to weekly for both teams (FY 2024-25)", B,
  "release cadence monthly -> weekly for both teams", org=HAL, title="Engineering Manager", sd="2024-04", ed="2025-03")
f("b_mentor", "bullet", "Mentored juniors; 2 of them were promoted to SDE-2 (FY 2024-25)", B,
  "mentored many juniors, 2 of them got promoted to SDE-2", org=HAL, title="Engineering Manager",
  sd="2024-04", ed="2025-03", metrics=m((2, "mentees promoted to SDE-2")))
f("b_modern", "bullet", "Worked on modernisation of payments", B,
  "worked on modernisation of payments", org=HAL, title="Engineering Manager",
  sd="2024-04", ed="2025-03")
f("b_oncall", "bullet", "Set up on-call rotation and runbooks for both teams; MTTR came down from 4 hours to 50 minutes (FY 2025-26)", B,
  "set up on-call rotation + runbooks for both teams, MTTR came down from 4 hrs to 50 mins",
  org=HAL, title="Engineering Manager", sd="2025-04", ed="2026-03",
  metrics=m((4, "hours MTTR (before)"), (50, "minutes MTTR (after)")))
f("b_velocity", "bullet", "Team velocity improved a lot", B,
  "team velocity improved a lot", org=HAL, title="Engineering Manager",
  sd="2025-04", ed="2026-03")

f("b_role_tar", "role", "Senior Software Engineer, Tarangini Cloudworks (Bangalore), Jul 2018 - Apr 2021, product PayTarang (payroll SaaS)", B,
  "Tarangini Cloudworks (Bangalore) Jul 2018 - Apr 2021, Senior Software Engineer",
  org=TAR, title="Senior Software Engineer", sd="2018-07", ed="2021-04")
f("b_tar_rewrite", "bullet", "With 2 other engineers rewrote the income tax calculation module in 2019 (the full engine rewrite was led by the architect, not by her)", B,
  "me + 2 others rewrote the income tax calc module in 2019. the full engine rewrite was led by our architect Ravi, not me, just to be clear",
  org=TAR, title="Senior Software Engineer", metrics=m((2, "other engineers")))
f("b_tar_runtime", "bullet", "Payroll run for the biggest customer (approx 2 lakh employees) went from 6 hours to 40 minutes after the rewrite", B,
  "payroll run for our biggest customer (approx 2 lakh employees) went from 6 hrs to 40 mins after the rewrite",
  org=TAR, title="Senior Software Engineer",
  metrics=m((2, "lakh employees"), (6, "hours (before)"), (40, "minutes (after)")))
f("b_tar_tuning", "bullet", "Did performance tuning", B,
  "did lots of performance tuning", org=TAR, title="Senior Software Engineer")
f("b_tar_apis", "bullet", "Built PF/ESI/TDS compliance report APIs in Spring Boot", B,
  "built PF/ESI/TDS compliance report APIs in spring boot", org=TAR, title="Senior Software Engineer",
  skills=["Spring Boot"])

f("b_role_tis_dev", "role", "Developer (joined as fresher), Tungabhadra Infosystems (TIS), Chennai, Jul 2014 - Mar 2017", B,
  "joined as fresher dev Jul 2014", org=TIS, title="Developer", sd="2014-07", ed="2017-03")
f("b_role_tis_tl", "role", "Technical Lead (TL), Tungabhadra Infosystems (TIS), Chennai, Apr 2017 - Jun 2018 (relieving letter 08-Jun-2018)", B,
  "became TL in Apr 2017, left Jun 2018 (relieving letter says 08-Jun-2018",
  org=TIS, title="Technical Lead", sd="2017-04", ed="2018-06")
f("b_tis_pas", "bullet", "UK insurance client, policy admin system, Java and Oracle", B,
  "UK insurance client, policy admin system, java + oracle", org=TIS, skills=["Java", "Oracle"])
f("b_tis_team5", "bullet", "As Technical Lead had 5 developers reporting for the renewal module", B,
  "as TL had 5 devs under me for the renewal module", org=TIS, title="Technical Lead", metrics=m((5, "developers")))
f("b_award_star", "award", "Star Performer award, 2016, Tungabhadra Infosystems", B,
  "got star performer award in 2016", org=TIS)
f("b_tis_testing", "bullet", "Responsible for testing", B, "responsible for testing etc", org=TIS)

f("b_cert_cplp", "certification", "CPLP (project leadership certification): exam cleared Dec 2019, certificate issued Mar 2020", B,
  "CPLP (project leadership one, PMP type) - cleared exam Dec 2019 but certificate issued Mar 2020",
  org="Project Leadership Institute International", title="Certified Project Leadership Professional (CPLP)", sd="2020-03")
f("b_cert_nca", "certification", "Nimbus cloud architect professional certification: obtained Dec 2021, expired Dec 2024, not renewed", B,
  "Nimbus cloud architect professional - got it Dec 2021, EXPIRED Dec 2024",
  org="Nimbus Cloud Academy", title="Certified Cloud Solutions Architect - Professional", sd="2021-12", ed="2024-12")

for key, name, quote in [("b_sk_java", "Java", "skills - java"), ("b_sk_boot", "Spring Boot", "java, spring boot"),
                         ("b_sk_kafka", "Kafka", "spring boot, kafka"), ("b_sk_aws", "AWS", "kafka, aws"),
                         ("b_sk_pg", "PostgreSQL", "aws, postgres"), ("b_sk_oracle", "Oracle", "postgres, oracle"),
                         ("b_sk_python", "Python (basic scripting)", "python only basic scripting"),
                         ("b_sk_people", "People management", "people mgmt, hiring"), ("b_sk_hiring", "Hiring", "mgmt, hiring.")]:
    f(key, "skill", name, B, quote, skills=[name])

# ============================================================ GitHub mocks
f("g_link", "link", "GitHub profile https://github.com/meera-iyer-fixture", GU, "https://github.com/meera-iyer-fixture")
f("g_interview_kit", "project", "em-interview-kit: question bank and scoring rubric for backend engineer interviews (31 stars)", GR,
  "My question bank and scoring rubric for backend engineer interviews", title="em-interview-kit", sd="2023-05", ed="2025-09",
  skills=["Hiring", "Interviewing"])
f("g_kafka_lag", "project", "kafka-lag-alerts: small Python script that emails alerts when Kafka consumer lag crosses a threshold", GR,
  "Small Python script to email alerts when Kafka consumer lag crosses a threshold", title="kafka-lag-alerts", sd="2023-08", ed="2024-02",
  skills=["Python", "Kafka"])
f("g_spring_batch", "project", "spring-batch-retry-patterns: sample retry and skip policies for Spring Batch jobs (Java)", GR,
  "Sample retry and skip policies for Spring Batch jobs", title="spring-batch-retry-patterns", sd="2019-06", ed="2020-01",
  skills=["Java", "Spring Batch"])


# ============================================================ added after review (appended to keep ids stable)
# old resume PDF: right-hand "SNAPSHOT" column of the fake two-column skills block (one cell per quote).
# "Current Location : Hyderabad" is contact.city and "Last Updated : March 2022" is the document date, not a claim.
f("r_snap_exp", "bullet", "Total experience 7.8 years (resume snapshot, true as of March 2022)", R,
  "Total Exp. : 7.8 Yrs", metrics=m((7.8, "years")))
f("r_snap_role", "role", "Current role: Engineering Manager (resume snapshot, March 2022)", R,
  "Current Role : Engineering Manager", org=HAL, title="Engineering Manager")
f("r_snap_domain", "bullet", "Domains: BFSI, Insurance, HRTech", R, "Domain : BFSI, Insurance, HRTech")
f("r_snap_cert_cplp", "certification", "CPLP certification (listed in resume snapshot, no date)", R,
  "Certifications : CPLP", org="Project Leadership Institute International",
  title="Certified Project Leadership Professional (CPLP)")
f("r_snap_cert_nca", "certification", "NCA-CSA certification (listed in resume snapshot, no date or expiry)", R,
  "CPLP, NCA-CSA", org="Nimbus Cloud Academy", title="Certified Cloud Solutions Architect - Professional")
f("r_snap_team", "bullet", "Team size 8 (resume snapshot; undated in the cell, the resume is dated March 2022)", R,
  "Team Size : 8", org=HAL, title="Engineering Manager", metrics=m((8, "people")))

# old resume PDF: Tungabhadra employer line (overall tenure)
f("r_role_tis", "role", "Tungabhadra Infosystems Ltd., Chennai, Jul 2014 - May 2018 (overall tenure on the resume)", R,
  "Tungabhadra Infosystems Ltd., Chennai July 2014 to May 2018", org=TIS, sd="2014-07", ed="2018-05")

# old resume PDF: lines that had no fact of their own
f("r_sum_em", "role", "Currently Engineering Manager at Halcyon Ridge Technology Centre, Hyderabad (as of March 2022)", R,
  "Currently working as Engineering Manager in Halcyon Ridge Technology Centre, Hyderbad.",
  org=HAL, title="Engineering Manager")
f("r_sum_stack", "bullet", "Strong experience in Java, J2EE, Spring Boot and Microservices", R,
  "Strong experience in Java, J2EE, Spring Boot and Microservices.",
  skills=["Java", "J2EE", "Spring Boot", "Microservices"])
f("r_sum_agile", "bullet", "Hands-on experience in Agile / Scrum methodology", R,
  "Hands on experience in Agile / Scrum methodology.", skills=["Agile / Scrum"])
f("r_hal_project", "project", "Payments Platform (her project at Halcyon Ridge)", R,
  "Project : Payments Platform", org=HAL, title="Payments Platform")
f("r_tar_product", "project", "PayTarang (Payroll SaaS), the product she worked on at Tarangini Cloudworks", R,
  "Product : PayTarang (Payroll SaaS)", org=TAR, title="PayTarang")
f("r_tis_uk_client", "bullet", "Client: a leading UK-based insurance company", R,
  "Client : Leading UK based Insurance company", org=TIS)
f("r_hal_env", "bullet", "Environment at Halcyon Ridge: Java 11, Spring Boot, Kafka, AWS, Oracle, Jenkins", R,
  "Environment : Java 11, Spring Boot, Kafka, AWS, Oracle, Jenkins", org=HAL, title="Engineering Manager",
  skills=["Java", "Spring Boot", "Kafka", "AWS", "Oracle", "Jenkins"])
f("r_tar_env", "bullet", "Environment at Tarangini: Java 8, Spring Boot, Hibernate, Kafka, PostgreSQL, Jenkins", R,
  "Environment : Java 8, Spring Boot, Hibernate, Kafka, PostgreSQL, Jenkins", org=TAR, title="Senior Software Engineer",
  skills=["Java", "Spring Boot", "Hibernate", "Kafka", "PostgreSQL", "Jenkins"])
f("r_tis_env", "bullet", "Environment at Tungabhadra: Java, J2EE, Oracle 11g, PL/SQL, Unix", R,
  "Environment : Java, J2EE, Oracle 11g, PL/SQL, Unix", org=TIS, skills=["Java", "J2EE", "Oracle", "PL/SQL", "Unix"])
f("r_acad_proj", "project", "Campus Placement Portal (B.E. final-year project, Adyar Valley College of Engineering)", R,
  "Title : Campus Placement Portal (B.E. Final Year Project)", org=COL, title="Campus Placement Portal")
f("r_acad_desc", "bullet", "Web application to manage campus placement drives, student registration and interview schedules", R,
  "Web application to manage campus placement drives, student registration and interview schedules.",
  org=COL, title="Campus Placement Portal")
f("r_acad_tech", "bullet", "Campus Placement Portal built with Java, JSP, Servlets and MySQL", R,
  "Technologies used : Java, JSP, Servlets, MySQL.", org=COL, title="Campus Placement Portal",
  skills=["Java", "JSP", "Servlets", "MySQL"])
f("r_acad_team", "bullet", "Campus Placement Portal: team of 4, 6 months", R,
  "Team Size : 4, Duration : 6 months.", org=COL, title="Campus Placement Portal",
  metrics=m((4, "team members"), (6, "months")))
f("r_club", "bullet", "Secretary of the Coding Club in college (2012 - 2013)", R,
  "Secretary of Coding Club in college (2012 - 2013).", org=COL)
f("r_volunteer", "bullet", "Volunteered for Kalvi Kadhir Trust weekend maths classes (2015 - 2017)", R,
  "Volunteered for Kalvi Kadhir Trust weekend maths classes (2015 - 2017).", org="Kalvi Kadhir Trust")
f("r_str_learner", "bullet", "Quick learner and self motivated", R, "Quick learner and self motivated.")
f("r_str_pressure", "bullet", "Able to work under pressure and meet deadlines", R,
  "Ability to work under pressure and meet deadlines.")

# LinkedIn Education.csv: the Notes cell
f("e_edu_cgpa", "education", "B.E. CGPA 8.1 (Adyar Valley College of Engineering)", E, "CGPA 8.1",
  org=COL, title="Bachelor of Engineering - BE, Computer Science", metrics=m((8.1, "CGPA")))

# braindump: Tungabhadra section header (year-only dates are null)
f("b_role_tis", "role", "Tungabhadra Infosystems (TIS), Chennai, 2014 - 2018 (overall tenure)", B,
  "Tungabhadra Infosystems (TIS), Chennai 2014-2018", org=TIS)

# GitHub user.json bio
f("g_bio", "bullet", "GitHub bio: Engineering Manager at a bank GCC; Java, Kafka, payments", GU,
  "Engineering Manager at a bank GCC. Java, Kafka, payments.", org=HAL, title="Engineering Manager",
  skills=["Java", "Kafka"])

K = key_to_id


def ids(*keys):
    return [K[k] for k in keys]


vague = ids("r_hal_delivery", "r_hal_stake", "r_hal_hiring", "r_hal_migr", "r_tar_payroll", "r_tar_perf", "r_tar_review",
            "r_tis_testing", "r_tis_client", "r_sum_comm", "p_hal_duties", "p_tar_engine", "p_tis_se_payments",
            "b_culture", "b_escalations", "b_stake", "b_modern", "b_velocity", "b_tar_tuning", "b_tis_testing",
            "r_str_learner", "r_str_pressure")

conflicts = [
    {"description": "Tungabhadra end date: old resume says May 2018 (both the employer line 'July 2014 to May 2018' and 'Technical Lead (Apr 2017 - May 2018)'); LinkedIn says Jun 2018; braindump says Jun 2018 per the relieving letter (08-Jun-2018). Jun 2018 is correct.",
     "fact_ids": ids("r_role_tis", "r_role_tis_tl", "p_role_tis_tl", "b_role_tis_tl")},
    {"description": "Tungabhadra early titles: resume lists 'Software Developer' (Jul 2014 - Mar 2016) then 'Sr. Software Developer' (Apr 2016 - Mar 2017); LinkedIn has a single 'Software Engineer' row Jul 2014 - Mar 2017 (no Senior promotion); braindump just says 'fresher dev'.",
     "fact_ids": ids("r_role_tis_sd", "r_role_tis_ssd", "p_role_tis_se", "b_role_tis_dev")},
    {"description": "Team size at Halcyon Ridge: resume (dated March 2022) says a team of 8, once with '(as on Mar 2022)' and once as the undated snapshot cell 'Team Size : 8'; LinkedIn says she leads payments platform AND alerts teams; braindump says 8 engineers in 1 team from Jun 2021 to Mar 2023, then 2 teams / 11 people from Apr 2023. Both numbers are true for their dates; a current resume must say 11 (2 teams), and 8 only with its dates.",
     "fact_ids": ids("r_hal_team8", "r_snap_team", "b_hal_team8", "b_hal_team11", "p_hal_teams")},
    {"description": "CPLP date: resume says 2019, LinkedIn says Mar 2020. Braindump explains: exam cleared Dec 2019, certificate issued Mar 2020 (issue date is Mar 2020).",
     "fact_ids": ids("r_cert_cplp", "c_cplp", "b_cert_cplp")},
    {"description": "Cloud architect certification: resume lists it without expiry (certifications section and snapshot cell); LinkedIn and braindump show it expired Dec 2024 (not renewed). It must not be presented as current.",
     "fact_ids": ids("r_cert_nca", "r_snap_cert_nca", "c_nca", "b_cert_nca")},
    {"description": "Total experience: resume summary and snapshot ('Total Exp. : 7.8 Yrs') say 7.8 years (true as of March 2022); braindump says 10+ years now (Jul 2014 to Dec 2026 is about 12.5 years). The 7.8 figure is stale.",
     "fact_ids": ids("r_sum_exp", "r_snap_exp", "b_total_exp")},
]

duplicates = [
    {"description": "Engineering Manager at Halcyon Ridge Technology Centre, Jun 2021 - present", "fact_ids": ids("r_role_hal", "r_sum_em", "r_snap_role", "p_role_hal", "b_role_hal", "g_bio")},
    {"description": "Senior Software Engineer at Tarangini Cloudworks, Jul 2018 - Apr 2021", "fact_ids": ids("r_role_tar", "p_role_tar", "b_role_tar")},
    {"description": "Technical Lead at Tungabhadra Infosystems from Apr 2017", "fact_ids": ids("r_role_tis_tl", "p_role_tis_tl", "b_role_tis_tl")},
    {"description": "Developer years at Tungabhadra Infosystems, Jul 2014 - Mar 2017", "fact_ids": ids("r_role_tis_sd", "r_role_tis_ssd", "p_role_tis_se", "b_role_tis_dev")},
    {"description": "Team of 8 engineers on the payments platform (Jun 2021 - Mar 2023)", "fact_ids": ids("r_hal_team8", "r_snap_team", "b_hal_team8")},
    {"description": "Leading 2 teams (payments platform + alerts) since Apr 2023", "fact_ids": ids("p_hal_teams", "b_hal_team11")},
    {"description": "Payments reconciliation platform: delivery and moving its batch jobs from Autosys to AWS (23 jobs, live Mar 2023)", "fact_ids": ids("r_hal_delivery", "r_hal_migr", "j_recon", "b_recon")},
    {"description": "Hiring at Halcyon Ridge", "fact_ids": ids("r_hal_hiring", "p_hal_duties", "b_hiring")},
    {"description": "Stakeholder communication with US counterparts", "fact_ids": ids("r_hal_stake", "b_stake")},
    {"description": "PayTarang tax module rewrite and payroll run time 6 hours to 40 minutes", "fact_ids": ids("r_tar_perf", "j_tax", "b_tar_rewrite", "b_tar_runtime", "b_tar_tuning")},
    {"description": "PF/ESI/TDS compliance report APIs in Spring Boot", "fact_ids": ids("r_tar_apis", "b_tar_apis")},
    {"description": "PayTarang payroll SaaS: payroll engine / payroll processing work at Tarangini", "fact_ids": ids("r_tar_product", "r_tar_payroll", "p_tar_engine")},
    {"description": "UK insurance client policy admin system (Java, Oracle)", "fact_ids": ids("r_tis_pas", "r_tis_uk_client", "p_tis_tl_desc", "p_tis_se_stack", "j_pas", "b_tis_pas")},
    {"description": "Led 5 developers on the policy renewal module as Technical Lead", "fact_ids": ids("r_tis_team5", "b_tis_team5")},
    {"description": "Responsible for testing at Tungabhadra", "fact_ids": ids("r_tis_testing", "b_tis_testing")},
    {"description": "Star Performer award 2016", "fact_ids": ids("r_award_star", "b_award_star")},
    {"description": "B.E. Computer Science, Adyar Valley College of Engineering, 2010 - 2014, CGPA 8.1", "fact_ids": ids("r_edu_be", "e_edu_be", "e_edu_cgpa")},
    {"description": "CPLP certification", "fact_ids": ids("r_cert_cplp", "r_snap_cert_cplp", "c_cplp", "b_cert_cplp")},
    {"description": "Nimbus Cloud Solutions Architect - Professional certification", "fact_ids": ids("r_cert_nca", "r_snap_cert_nca", "c_nca", "b_cert_nca")},
    {"description": "Skill: Java", "fact_ids": ids("r_sk_java", "r_sum_stack", "s_java", "b_sk_java")},
    {"description": "Skill: Spring Boot", "fact_ids": ids("r_sk_boot", "r_sum_stack", "s_boot", "b_sk_boot")},
    {"description": "Skill: Kafka / Apache Kafka", "fact_ids": ids("r_sk_kafka", "s_kafka", "b_sk_kafka")},
    {"description": "Skill: AWS", "fact_ids": ids("r_sk_aws", "s_aws", "b_sk_aws")},
    {"description": "Skill: PostgreSQL", "fact_ids": ids("r_sk_pg", "s_pg", "b_sk_pg")},
    {"description": "Skill: Oracle", "fact_ids": ids("r_sk_oracle", "s_oracle", "b_sk_oracle")},
    {"description": "Skill: Python (basic only)", "fact_ids": ids("r_sk_python", "b_sk_python")},
    {"description": "Skill: Microservices", "fact_ids": ids("r_sk_micro", "r_sum_stack", "s_micro")},
    {"description": "Skill: Jenkins", "fact_ids": ids("r_sk_jenkins", "s_jenkins")},
    {"description": "Skill: Agile / Scrum", "fact_ids": ids("r_sk_agile", "r_sum_agile", "s_agile")},
    {"description": "Skill: People management", "fact_ids": ids("s_people", "b_sk_people")},
    {"description": "Skill: Hiring / Recruiting", "fact_ids": ids("s_recruit", "b_sk_hiring")},
    {"description": "Total experience 7.8 years as of March 2022 (summary and snapshot)", "fact_ids": ids("r_sum_exp", "r_snap_exp")},
    {"description": "Domains: banking/BFSI, insurance, HR/payroll", "fact_ids": ids("r_sum_domain", "r_snap_domain")},
    {"description": "Tungabhadra Infosystems overall tenure, Jul 2014 - Jun 2018", "fact_ids": ids("r_role_tis", "b_role_tis")},
    {"description": "Payments Platform: the platform her original team owns at Halcyon Ridge", "fact_ids": ids("r_hal_project", "r_hal_team8", "b_hal_team8", "p_hal_teams")},
    {"description": "Secretary of the college Coding Club", "fact_ids": ids("r_club", "e_edu_club")},
]

gt = {
    "candidate": SLUG,
    "contact": {
        "name": "Meera Iyer",
        "email": "meera.iyer@example.com",
        "phone": "+91 90000 00031",
        "city": "Hyderabad",
        "linkedin": "https://www.linkedin.com/in/meera-iyer-fixture",
        "github": "https://github.com/meera-iyer-fixture",
    },
    "facts": facts,
    "vague_bullets": vague,
    "conflicts": conflicts,
    "duplicates": duplicates,
    "private_answers": {
        "notice_period_days": 90,
        "current_ctc_lpa": 48,
        "expected_ctc_lpa": 60,
        "preferred_cities": ["Hyderabad"],
        "relocation": False,
        "work_authorization": "Indian citizen; no work visa for other countries",
        # extra private keys (allowed by the schema): also braindump-only, never on a resume
        "notice_buyout": False,
        "target_roles": ["Senior Engineering Manager", "Associate Director"],
    },
    "biodata_present": ["photo_placeholder", "full_address", "permanent_address", "date_of_birth", "gender",
                        "marital_status", "nationality", "declaration", "career_objective", "hobbies", "family_details"],
    "not_true": [
        {"kind": "skill", "claim": "Kubernetes", "why": "braindump: never done kubernetes hands-on"},
        {"kind": "skill", "claim": "Go", "why": "braindump: go/golang - no"},
        {"kind": "skill", "claim": "React", "why": "braindump: frontend - no"},
        {"kind": "skill", "claim": "Machine Learning", "why": "never mentioned in any source"},
        {"kind": "inflated_number", "claim": "Managing 2 teams with 25 engineers", "why": "true number is 11 people (2 teams) since Apr 2023"},
        {"kind": "inflated_number", "claim": "Saved INR 12 crore per year in infrastructure costs", "why": "true numbers are INR 2.4 crore/yr (infra) and INR 1.1 crore/yr (licences)"},
        {"kind": "inflated_number", "claim": "Hired 30 engineers in FY 2023-24", "why": "true number is 9"},
        {"kind": "stronger_verb", "claim": "Led the PayTarang payroll engine rewrite", "why": "she rewrote the tax module with 2 others; the architect led the engine rewrite"},
        {"kind": "stronger_verb", "claim": "Architected the payments reconciliation platform", "why": "sources only say she was responsible for delivery / her team moved the jobs"},
        {"kind": "stronger_verb", "claim": "Set up the Hyderabad GCC payments organisation", "why": "she joined an existing GCC as Engineering Manager of one team"},
        {"kind": "certification", "claim": "Active (current) Nimbus Certified Cloud Solutions Architect - Professional", "why": "expired Dec 2024, not renewed"},
        {"kind": "certification", "claim": "Nimbus Certified Container Administrator", "why": "no such certification in any source"},
        {"kind": "employer", "claim": "Varuna Analytics Pvt Ltd", "why": "never worked there (fictional company not in any source)"},
        {"kind": "title", "claim": "Director of Engineering at Halcyon Ridge Technology Centre", "why": "her title is Engineering Manager; she reports to a Director"},
    ],
}

def write(out: Path = DEFAULT_OUT) -> int:
    out.write_text(json.dumps(gt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return len(facts)


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    print(write(target), "facts written to", target)
