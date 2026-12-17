/**
 * Named aliases for the generated contract types (src/lib/api/schema.d.ts, from contracts/app-openapi.yaml).
 * Regenerate the schema with `npm run gen:api`; never edit schema.d.ts by hand.
 */
import type { components, paths } from "./schema";

type S = components["schemas"];

export type ApiErrorBody = S["Error"];
export type Credentials = S["Credentials"];
export type Session = S["Session"];
export type Me = S["Me"];
export type Consent = S["Consent"];
export type Fact = S["Fact"];
export type FactList = S["FactList"];
export type FactStatus = S["FactStatus"];
export type FactType = S["FactType"];
export type FactVisibility = S["FactVisibility"];
export type FactCreate = S["FactCreate"];
export type FactUpdate = S["FactUpdate"];
export type Metric = S["Metric"];
export type Evidence = S["Evidence"];
export type ImportResult = S["ImportResult"];
export type AnswersSuggestion = S["AnswersSuggestion"];
export type Source = S["Source"];
export type SourceList = S["SourceList"];
export type Contact = S["Contact"];
export type ContactRecord = S["ContactRecord"];
export type Answers = S["Answers"];
export type AnswersUpdate = S["AnswersUpdate"];
export type ApiScope = S["ApiScope"];
export type ApiKey = S["ApiKey"];
export type ApiKeyList = S["ApiKeyList"];
export type ApiKeyCreateRequest = S["ApiKeyCreateRequest"];
export type ApiKeyCreated = S["ApiKeyCreated"];
export type Suggestion = S["Suggestion"];
export type SuggestionList = S["SuggestionList"];
export type SuggestionDecision = S["SuggestionDecision"];
export type SuggestionAcceptRequest = S["SuggestionAcceptRequest"];
export type SuggestedFact = S["SuggestedFact"];
export type AppMeta = S["AppMeta"];
export type JsonResume = S["JsonResume"];
export type RawExport = S["RawExport"];
export type JobList = S["JobList"];
export type Job = S["Job"];
export type ResumeList = S["ResumeList"];
export type ResumeListItem = S["ResumeListItem"];
export type Resume = S["Resume"];
export type ResumeCreateRequest = S["ResumeCreateRequest"];
export type Audience = S["Audience"];
export type Bullet = S["Bullet"];
export type Section = S["Section"];
export type HonestyReport = S["HonestyReport"];
export type DroppedBullet = S["DroppedBullet"];
export type CodeCheck = S["CodeCheck"];
export type JudgeVerdict = S["JudgeVerdict"];
export type KeywordCoverage = S["KeywordCoverage"];
export type Gap = S["Gap"];
export type JobRef = S["JobRef"];
export type InterviewStartRequest = S["InterviewStartRequest"];
export type InterviewSession = S["InterviewSession"];
export type InterviewAnswer = S["InterviewAnswer"];
export type InterviewTurn = S["InterviewTurn"];
export type InterviewProposal = S["InterviewProposal"];
export type ProposalDecision = S["ProposalDecision"];
export type InterviewSessionExport = S["InterviewSessionExport"];
export type WorkAuthorization = NonNullable<Answers["work_authorization"]>;
export type ExportFormat = "json_resume" | "raw";
export type SuggestionStatus = Suggestion["status"];

/** Every scope a key can hold, in display order. Mirrors `ApiScope` in the contract. */
export const ALL_SCOPES = [
  "profile:read",
  "resumes:read",
  "resumes:write",
  "suggestions:write",
  "contact:read",
  "answers:read",
] as const satisfies readonly ApiScope[];

export const FACT_TYPES = [
  "role",
  "bullet",
  "skill",
  "education",
  "project",
  "certification",
  "award",
  "language",
] as const satisfies readonly FactType[];

export const AUDIENCES = ["startup", "gcc", "mnc", "government"] as const satisfies readonly Audience[];

/**
 * Optional fields the wave-3 interview service adds to a turn (backend/app/interview/engine.py `_decorate`; the
 * contract's InterviewTurn does not list them yet). The UI uses them when present and works them out itself
 * otherwise. `progress.index` is 1-based (the target's position in the session; `total` on a done turn).
 * `write_own_text` (+ `note`) marks a code-built proposal (AI_PROVIDER=none): the candidate writes the bullet.
 */
export type TurnExtras = {
  target_fact?: Fact | null;
  progress?: { index: number; total: number };
  write_own_text?: boolean;
  note?: string;
};
export type InterviewTurnIn = InterviewTurn & TurnExtras;
export type InterviewSessionIn = { session_id: string; turn: InterviewTurnIn };

/** The 200/201 JSON body of an operation, straight from the generated `paths`. */
export type JsonResponse<
  P extends keyof paths,
  M extends keyof paths[P],
  Code extends number,
> = paths[P][M] extends {
  responses: { [K in Code]: { content: { "application/json": infer R } } };
}
  ? R
  : never;

/** The JSON request body of an operation, straight from the generated `paths`. */
export type JsonRequest<P extends keyof paths, M extends keyof paths[P]> =
  paths[P][M] extends {
    requestBody?: { content: { "application/json": infer B } };
  }
    ? B
    : never;
