"""A tech/skill vocabulary and a matcher that finds skill mentions in a line.

Every alias maps to one canonical key, so "Postgres", "PostgreSQL" and "postgresql" compare
equal. Words that are also ordinary English ("Go", "Spring", "React", "Express", "Jest") match
only when capitalised; "Go" also not at the start of a sentence.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

from app.honesty.text import sentence_starts, word_list

# canonical key -> aliases. An alias in CASE_SENSITIVE only matches with that exact case.
VOCAB: dict[str, tuple[str, ...]] = {
    # languages
    "java": ("Java",),
    "python": ("Python", "Python3", "Python 3"),
    "c": ("C",),
    "c++": ("C++", "CPP"),
    "c#": ("C#",),
    "go": ("Go", "Golang", "Go lang"),
    "rust": ("Rust",),
    "scala": ("Scala",),
    "kotlin": ("Kotlin",),
    "swift": ("Swift",),
    "typescript": ("TypeScript", "TS"),
    "javascript": ("JavaScript", "JS", "ECMAScript", "ES6"),
    "php": ("PHP",),
    "ruby": ("Ruby",),
    "perl": ("Perl",),
    "r": ("R",),
    "matlab": ("MATLAB",),
    "dart": ("Dart",),
    "haskell": ("Haskell",),
    "elixir": ("Elixir",),
    "groovy": ("Groovy",),
    "cobol": ("COBOL",),
    "solidity": ("Solidity",),
    "bash": ("Bash", "Shell scripting", "shell scripts"),
    "powershell": ("PowerShell",),
    "sql": ("SQL",),
    "pl/sql": ("PL/SQL", "PLSQL"),
    # web and backend frameworks
    "html": ("HTML", "HTML5"),
    "css": ("CSS", "CSS3"),
    "tailwind": ("Tailwind", "Tailwind CSS", "TailwindCSS"),
    "bootstrap": ("Bootstrap",),
    "sass": ("SASS", "SCSS"),
    "react": ("React", "React.js", "ReactJS", "React JS"),
    "react native": ("React Native",),
    "redux": ("Redux",),
    "next.js": ("Next.js", "NextJS"),
    "angular": ("Angular", "AngularJS", "Angular.js"),
    "vue": ("Vue", "Vue.js", "VueJS"),
    "svelte": ("Svelte",),
    "jquery": ("jQuery",),
    "node.js": ("Node.js", "NodeJS", "Node JS", "Node"),
    "express.js": ("Express.js", "ExpressJS", "Express"),
    "django": ("Django",),
    "flask": ("Flask",),
    "fastapi": ("FastAPI",),
    "laravel": ("Laravel",),
    "rails": ("Ruby on Rails", "Rails", "RoR"),
    "asp.net": ("ASP.NET",),
    ".net": (".NET", "dotnet", "DotNet"),
    "graphql": ("GraphQL",),
    "grpc": ("gRPC",),
    "rest": ("REST", "REST APIs", "REST API", "RESTful", "RESTful APIs", "RESTful API"),
    "websockets": ("WebSockets", "WebSocket"),
    "spring": ("Spring", "Spring Framework"),
    "spring boot": ("Spring Boot", "SpringBoot"),
    "spring batch": ("Spring Batch",),
    "spring mvc": ("Spring MVC",),
    "hibernate": ("Hibernate",),
    "jpa": ("JPA",),
    "jdbc": ("JDBC",),
    "j2ee": ("J2EE", "Java EE", "JEE"),
    "jsp": ("JSP",),
    "servlets": ("Servlets", "Servlet"),
    "struts": ("Struts",),
    "swing": ("Swing", "Java Swing"),
    # data stores and messaging
    "mysql": ("MySQL",),
    "postgresql": ("PostgreSQL", "Postgres", "Postgre SQL"),
    "oracle": ("Oracle", "Oracle Database", "Oracle DB"),
    "mongodb": ("MongoDB", "Mongo"),
    "redis": ("Redis",),
    "cassandra": ("Cassandra",),
    "dynamodb": ("DynamoDB",),
    "sqlite": ("SQLite",),
    "sql server": ("SQL Server", "MSSQL", "MS SQL"),
    "mariadb": ("MariaDB",),
    "neo4j": ("Neo4j",),
    "elasticsearch": ("Elasticsearch", "Elastic Search", "OpenSearch"),
    "snowflake": ("Snowflake",),
    "bigquery": ("BigQuery",),
    "redshift": ("Redshift",),
    "kafka": ("Kafka", "Apache Kafka"),
    "kafka streams": ("Kafka Streams",),
    "rabbitmq": ("RabbitMQ",),
    "activemq": ("ActiveMQ",),
    "ibm mq": ("IBM MQ", "WebSphere MQ"),
    "bullmq": ("BullMQ",),
    "celery": ("Celery",),
    "sqs": ("SQS", "Amazon SQS"),
    # cloud, devops, ops
    "aws": ("AWS", "Amazon Web Services"),
    "ec2": ("EC2", "Amazon EC2"),
    "s3": ("S3", "Amazon S3"),
    "lambda": ("Lambda", "AWS Lambda"),
    "aws step functions": ("AWS Step Functions", "Step Functions"),
    "cloudformation": ("CloudFormation",),
    "azure": ("Azure", "Microsoft Azure"),
    "gcp": ("GCP", "Google Cloud", "Google Cloud Platform"),
    "docker": ("Docker",),
    "kubernetes": ("Kubernetes", "K8s", "k8s"),
    "helm": ("Helm",),
    "openshift": ("OpenShift",),
    "terraform": ("Terraform",),
    "ansible": ("Ansible",),
    "jenkins": ("Jenkins",),
    "github actions": ("GitHub Actions",),
    "gitlab ci": ("GitLab CI",),
    "ci/cd": ("CI/CD", "CICD", "CI CD"),
    "devops": ("DevOps",),
    "nginx": ("Nginx", "NGINX"),
    "tomcat": ("Tomcat", "Apache Tomcat"),
    "weblogic": ("WebLogic",),
    "jboss": ("JBoss",),
    "autosys": ("Autosys", "AutoSys"),
    "airflow": ("Airflow", "Apache Airflow"),
    "linux": ("Linux",),
    "unix": ("Unix", "UNIX"),
    "prometheus": ("Prometheus",),
    "grafana": ("Grafana",),
    "datadog": ("Datadog",),
    "splunk": ("Splunk",),
    "kibana": ("Kibana",),
    "elk": ("ELK",),
    "new relic": ("New Relic",),
    "heroku": ("Heroku",),
    "vercel": ("Vercel",),
    "netlify": ("Netlify",),
    "firebase": ("Firebase",),
    # tools
    "git": ("Git",),
    "github": ("GitHub",),
    "gitlab": ("GitLab",),
    "bitbucket": ("Bitbucket",),
    "maven": ("Maven",),
    "gradle": ("Gradle",),
    "junit": ("JUnit",),
    "mockito": ("Mockito",),
    "testng": ("TestNG",),
    "pytest": ("pytest", "PyTest"),
    "jest": ("Jest",),
    "mocha": ("Mocha",),
    "cypress": ("Cypress",),
    "selenium": ("Selenium",),
    "playwright": ("Playwright",),
    "postman": ("Postman",),
    "swagger": ("Swagger", "OpenAPI"),
    "sonarqube": ("SonarQube",),
    "jira": ("JIRA", "Jira"),
    "confluence": ("Confluence",),
    "eclipse": ("Eclipse",),
    "intellij": ("IntelliJ", "IntelliJ IDEA"),
    "webpack": ("Webpack",),
    "figma": ("Figma",),
    "microsoft office": ("Microsoft Office", "MS Office", "MS-Office"),
    "excel": ("Excel", "MS Excel"),
    "power bi": ("Power BI", "PowerBI"),
    "tableau": ("Tableau",),
    # mobile
    "android": ("Android",),
    "ios": ("iOS",),
    "flutter": ("Flutter",),
    "swiftui": ("SwiftUI",),
    "xamarin": ("Xamarin",),
    # data and ML
    "spark": ("Spark", "Apache Spark"),
    "pyspark": ("PySpark",),
    "hadoop": ("Hadoop",),
    "hive": ("Hive",),
    "flink": ("Flink", "Apache Flink"),
    "pandas": ("Pandas",),
    "numpy": ("NumPy",),
    "matplotlib": ("Matplotlib",),
    "scikit-learn": ("scikit-learn", "sklearn", "Scikit Learn"),
    "tensorflow": ("TensorFlow",),
    "keras": ("Keras",),
    "pytorch": ("PyTorch",),
    "opencv": ("OpenCV",),
    "cnn": ("CNN", "CNNs"),
    "mobilenet": ("MobileNet", "MobileNetV2"),
    "machine learning": ("Machine Learning", "ML"),
    "deep learning": ("Deep Learning",),
    "transfer learning": ("Transfer Learning",),
    "computer vision": ("Computer Vision",),
    "nlp": ("NLP", "Natural Language Processing"),
    "llm": ("LLM", "LLMs"),
    # practices
    "agile": ("Agile",),
    "scrum": ("Scrum",),
    "kanban": ("Kanban",),
    "tdd": ("TDD",),
    "oop": ("OOP", "OOPs", "OOPS", "Object Oriented Programming", "Object-Oriented Programming"),
    "sdlc": ("SDLC",),
    "data structures": (
        "Data Structures",
        "Data Structures and Algorithms",
        "DSA",
    ),
    "microservices": ("Microservices", "Microservice", "Micro-services"),
}

CASE_SENSITIVE = word_list(
    """
    C Go Rust Swift TS JS Ruby R Dart Bash Bootstrap React Vue Angular Node Express Flask Rails
    RoR Spring Swing Struts Oracle Mongo Snowflake Celery Lambda Helm Spark Hive Flink Pandas Jest
    Mocha Cypress Selenium Playwright Swagger Eclipse Excel Agile Scrum ML ELK CNN CNNs Kanban
    Confluence
    """
) | {"Go lang"}

# A verified specific skill also backs its general family ("Spring Boot" backs "Spring").
IMPLIES: dict[str, frozenset[str]] = {
    "spring boot": frozenset({"spring", "java"}),
    "spring batch": frozenset({"spring", "java"}),
    "spring mvc": frozenset({"spring", "java"}),
    "j2ee": frozenset({"java"}),
    "swing": frozenset({"java"}),
    "aws step functions": frozenset({"aws"}),
    "ec2": frozenset({"aws"}),
    "s3": frozenset({"aws"}),
    "lambda": frozenset({"aws"}),
    "kafka streams": frozenset({"kafka"}),
    "pyspark": frozenset({"spark", "python"}),
    "next.js": frozenset({"react"}),
    "pl/sql": frozenset({"sql", "oracle"}),
    "mysql": frozenset({"sql"}),
    "postgresql": frozenset({"sql"}),
    "sql server": frozenset({"sql"}),
    "deep learning": frozenset({"machine learning"}),
    "transfer learning": frozenset({"machine learning", "deep learning"}),
    "cnn": frozenset({"deep learning", "machine learning"}),
    "scrum": frozenset({"agile"}),
}

_ALIAS_TO_KEY: dict[str, str] = {}
for _key, _aliases in VOCAB.items():
    for _alias in _aliases:
        _ALIAS_TO_KEY[_alias.lower()] = _key


# Case-sensitive skills written in lower case still count where the context makes the tech
# reading certain: "a react dashboard", "services in go".
_LOWERCASE_CONTEXT: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "react",
        re.compile(
            r"(?<![A-Za-z0-9_])(?P<s>react)(?=\s+(?:dashboard|app|apps|front[\s-]?end|ui|"
            r"components?|hooks|native|application|web\s+app|pages?|client|spa|code|frontend)\b)"
        ),
    ),
    (
        "go",
        re.compile(
            r"(?:\b(?:in|with|using|via|and|or)\s+|,\s*)(?P<s>go)"
            r"(?=\s*(?:$|[,.;:)]|\s+(?:at|for|services?|microservices?|code|backend|apis?|and|or|"
            r"\()\b))"
        ),
    ),
)


@dataclass(frozen=True)
class SkillMention:
    key: str
    text: str
    start: int
    end: int


def _alias_pattern(alias: str) -> str:
    body = re.escape(alias).replace(r"\ ", r"[\s-]+")
    lead = r"(?<![A-Za-z0-9_.&/+#])" if len(alias) == 1 else r"(?<![A-Za-z0-9_])"
    tail = r"(?![A-Za-z0-9_+#])"
    if len(alias) == 1:
        tail = r"(?![A-Za-z0-9_+#.&])"
    return lead + body + tail


@lru_cache(maxsize=2)
def _compiled(skill_context: bool) -> tuple[re.Pattern[str], re.Pattern[str] | None]:
    sensitive: set[str] = set()
    insensitive: set[str] = set()
    for aliases in VOCAB.values():
        for alias in aliases:
            if alias in CASE_SENSITIVE and not skill_context:
                sensitive.add(alias)
            else:
                insensitive.add(alias.lower())
    ins = re.compile(
        "|".join(_alias_pattern(a) for a in sorted(insensitive, key=len, reverse=True)),
        re.IGNORECASE,
    )
    sen = (
        re.compile("|".join(_alias_pattern(a) for a in sorted(sensitive, key=len, reverse=True)))
        if sensitive
        else None
    )
    return ins, sen


def find_skills(text: str, *, skill_context: bool = False) -> list[SkillMention]:
    """Skill mentions in ``text``, longest match first, without overlaps.

    ``skill_context=True`` is for strings already known to be skills (a fact's ``skills``
    list), where every alias matches case-insensitively.
    """
    text = text or ""
    if not text:
        return []
    ins, sen = _compiled(skill_context)
    candidates: list[SkillMention] = []
    for pattern in (ins, sen):
        if pattern is None:
            continue
        for m in pattern.finditer(text):
            alias = re.sub(r"[\s-]+", " ", m.group(0)).lower()
            key = _ALIAS_TO_KEY.get(alias) or _ALIAS_TO_KEY.get(m.group(0).lower())
            if key is None:
                continue
            candidates.append(SkillMention(key, m.group(0), m.start(), m.end()))
    if not skill_context:
        for key, pattern in _LOWERCASE_CONTEXT:
            for m in pattern.finditer(text):
                candidates.append(SkillMention(key, m.group("s"), m.start("s"), m.end("s")))
    starts = sentence_starts(text) if not skill_context else set()
    out: list[SkillMention] = []
    taken: list[tuple[int, int]] = []
    for cand in sorted(candidates, key=lambda c: (-(c.end - c.start), c.start)):
        if any(cand.start < e and s < cand.end for s, e in taken):
            continue
        if (
            cand.key == "go"
            and cand.text == "Go"
            and (cand.start in starts or text[cand.end : cand.end + 1] == "-")
        ):
            continue
        taken.append((cand.start, cand.end))
        out.append(cand)
    out.sort(key=lambda c: c.start)
    return out


def skill_keys(names: Iterable[str]) -> set[str]:
    """Canonical keys for a list of skill names (a fact's ``skills`` or verified skills)."""
    keys: set[str] = set()
    for name in names:
        if not isinstance(name, str) or not name.strip():
            continue
        whole = re.sub(r"\s+", " ", name.strip()).lower()
        if whole in _ALIAS_TO_KEY:
            keys.add(_ALIAS_TO_KEY[whole])
        # A short entry ("AWS (EC2, S3, Lambda)") is a skill list: match every alias in it.
        # A longer one is prose, where ambiguous words ("Go") need their usual care.
        short = len(name.split()) <= 4
        keys.update(m.key for m in find_skills(name, skill_context=short))
        # Unknown skills still count under their own normalised name.
        keys.add(normalise_name(name))
    return expand(keys)


def expand(keys: Iterable[str]) -> set[str]:
    out = set(keys)
    for key in list(out):
        out |= IMPLIES.get(key, frozenset())
    return out


def normalise_name(name: str) -> str:
    """Lower-case, drop a parenthetical and punctuation: "Python (basic)" -> "python"."""
    name = re.sub(r"\(.*?\)", " ", name)
    name = re.sub(r"[^a-z0-9+#./ ]", " ", name.lower())
    return re.sub(r"\s+", " ", name).strip()
