/**
 * Typed client for the private web-app API (contracts/app-openapi.yaml). One function per operation the
 * wave-2 pages use, plus the read-only list calls wave 3 will build on. Request and response types come from
 * the generated `paths`, so a contract change that breaks a page fails `npm run build`.
 */
import { send } from "./http";
import type {
  ExportFormat,
  InterviewSessionIn,
  InterviewTurnIn,
  FactStatus,
  FactType,
  JsonRequest,
  JsonResponse,
  SuggestionStatus,
} from "./types";


export const api = {
  // auth
  signup: async (body: JsonRequest<"/app/auth/signup", "post">) =>
    (await send<JsonResponse<"/app/auth/signup", "post", 201>>({ method: "POST", path: "/app/auth/signup", json: body })).data,
  login: async (body: JsonRequest<"/app/auth/login", "post">) =>
    (await send<JsonResponse<"/app/auth/login", "post", 200>>({ method: "POST", path: "/app/auth/login", json: body })).data,
  me: async () =>
    (await send<JsonResponse<"/app/auth/me", "get", 200>>({ method: "GET", path: "/app/auth/me" })).data,
  logout: async () => {
    await send<null>({ method: "POST", path: "/app/auth/logout" });
  },

  // consent and meta
  recordConsent: async (body: JsonRequest<"/app/consent", "post">) =>
    (await send<JsonResponse<"/app/consent", "post", 200>>({ method: "POST", path: "/app/consent", json: body })).data,
  meta: async () =>
    (await send<JsonResponse<"/app/meta", "get", 200>>({ method: "GET", path: "/app/meta" })).data,

  // imports
  importResume: async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return (await send<JsonResponse<"/app/imports/resume", "post", 201>>({ method: "POST", path: "/app/imports/resume", form })).data;
  },
  importLinkedin: async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return (await send<JsonResponse<"/app/imports/linkedin", "post", 201>>({ method: "POST", path: "/app/imports/linkedin", form })).data;
  },
  importGithub: async (body: JsonRequest<"/app/imports/github", "post">) =>
    (await send<JsonResponse<"/app/imports/github", "post", 201>>({ method: "POST", path: "/app/imports/github", json: body })).data,
  importBraindump: async (body: JsonRequest<"/app/imports/braindump", "post">) =>
    (await send<JsonResponse<"/app/imports/braindump", "post", 201>>({ method: "POST", path: "/app/imports/braindump", json: body })).data,
  listSources: async () =>
    (await send<JsonResponse<"/app/sources", "get", 200>>({ method: "GET", path: "/app/sources" })).data,

  // facts
  listFacts: async (params: { status?: FactStatus; type?: FactType; q?: string } = {}) =>
    (await send<JsonResponse<"/app/facts", "get", 200>>({ method: "GET", path: "/app/facts", query: params })).data,
  createFact: async (body: JsonRequest<"/app/facts", "post">) =>
    (await send<JsonResponse<"/app/facts", "post", 201>>({ method: "POST", path: "/app/facts", json: body })).data,
  updateFact: async (id: string, body: JsonRequest<"/app/facts/{id}", "patch">) =>
    (await send<JsonResponse<"/app/facts/{id}", "patch", 200>>({ method: "PATCH", path: `/app/facts/${encodeURIComponent(id)}`, json: body })).data,
  verifyFact: async (id: string) =>
    (await send<JsonResponse<"/app/facts/{id}/verify", "post", 200>>({ method: "POST", path: `/app/facts/${encodeURIComponent(id)}/verify` })).data,
  rejectFact: async (id: string) =>
    (await send<JsonResponse<"/app/facts/{id}/reject", "post", 200>>({ method: "POST", path: `/app/facts/${encodeURIComponent(id)}/reject` })).data,
  restoreFact: async (id: string) =>
    (await send<JsonResponse<"/app/facts/{id}/restore", "post", 200>>({ method: "POST", path: `/app/facts/${encodeURIComponent(id)}/restore` })).data,

  // private data
  getContact: async () =>
    (await send<JsonResponse<"/app/contact", "get", 200>>({ method: "GET", path: "/app/contact" })).data,
  putContact: async (body: JsonRequest<"/app/contact", "put">) =>
    (await send<JsonResponse<"/app/contact", "put", 200>>({ method: "PUT", path: "/app/contact", json: body })).data,
  getAnswers: async () =>
    (await send<JsonResponse<"/app/answers", "get", 200>>({ method: "GET", path: "/app/answers" })).data,
  putAnswers: async (body: JsonRequest<"/app/answers", "put">) =>
    (await send<JsonResponse<"/app/answers", "put", 200>>({ method: "PUT", path: "/app/answers", json: body })).data,

  // keys
  listKeys: async () =>
    (await send<JsonResponse<"/app/keys", "get", 200>>({ method: "GET", path: "/app/keys" })).data,
  createKey: async (body: JsonRequest<"/app/keys", "post">) =>
    (await send<JsonResponse<"/app/keys", "post", 201>>({ method: "POST", path: "/app/keys", json: body })).data,
  revokeKey: async (id: string) => {
    await send<null>({ method: "DELETE", path: `/app/keys/${encodeURIComponent(id)}` });
  },

  // suggestions
  listSuggestions: async (status: SuggestionStatus = "pending") =>
    (await send<JsonResponse<"/app/suggestions", "get", 200>>({ method: "GET", path: "/app/suggestions", query: { status } })).data,
  acceptSuggestion: async (id: string, body: JsonRequest<"/app/suggestions/{id}/accept", "post">) =>
    (await send<JsonResponse<"/app/suggestions/{id}/accept", "post", 200>>({ method: "POST", path: `/app/suggestions/${encodeURIComponent(id)}/accept`, json: body })).data,
  rejectSuggestion: async (id: string) =>
    (await send<JsonResponse<"/app/suggestions/{id}/reject", "post", 200>>({ method: "POST", path: `/app/suggestions/${encodeURIComponent(id)}/reject` })).data,

  // account
  exportData: async (format: ExportFormat) => {
    const res = await send<JsonResponse<"/app/export", "get", 200>>({ method: "GET", path: "/app/export", query: { format } });
    return { data: res.data, contentDisposition: res.headers.get("Content-Disposition") };
  },
  deleteAccount: async (body: JsonRequest<"/app/account", "delete">) => {
    await send<null>({ method: "DELETE", path: "/app/account", json: body });
  },

  // interview
  startInterview: async (body?: JsonRequest<"/app/interview/sessions", "post">) =>
    (await send<JsonResponse<"/app/interview/sessions", "post", 201>>({ method: "POST", path: "/app/interview/sessions", json: body })).data as InterviewSessionIn,
  answerInterview: async (sessionId: string, body: JsonRequest<"/app/interview/sessions/{id}/answer", "post">) =>
    (await send<JsonResponse<"/app/interview/sessions/{id}/answer", "post", 200>>({
      method: "POST",
      path: `/app/interview/sessions/${encodeURIComponent(sessionId)}/answer`,
      json: body,
    })).data as InterviewTurnIn,
  acceptProposal: async (sessionId: string, n: number) =>
    (await send<JsonResponse<"/app/interview/sessions/{id}/proposals/{n}/accept", "post", 201>>({
      method: "POST",
      path: `/app/interview/sessions/${encodeURIComponent(sessionId)}/proposals/${n}/accept`,
    })).data,
  rejectProposal: async (sessionId: string, n: number) =>
    (await send<JsonResponse<"/app/interview/sessions/{id}/proposals/{n}/reject", "post", 200>>({
      method: "POST",
      path: `/app/interview/sessions/${encodeURIComponent(sessionId)}/proposals/${n}/reject`,
    })).data,

  // jobs (JobPulse, proxied by the backend)
  listJobs: async (cursor?: string) =>
    (await send<JsonResponse<"/app/jobs", "get", 200>>({ method: "GET", path: "/app/jobs", query: { cursor } })).data,
  getJob: async (id: string) =>
    (await send<JsonResponse<"/app/jobs/{id}", "get", 200>>({ method: "GET", path: `/app/jobs/${encodeURIComponent(id)}` })).data,

  // resumes (immutable: a change makes a new one)
  listResumes: async () =>
    (await send<JsonResponse<"/app/resumes", "get", 200>>({ method: "GET", path: "/app/resumes" })).data,
  createResume: async (body: JsonRequest<"/app/resumes", "post">) =>
    (await send<JsonResponse<"/app/resumes", "post", 201>>({ method: "POST", path: "/app/resumes", json: body })).data,
  getResume: async (id: string) =>
    (await send<JsonResponse<"/app/resumes/{id}", "get", 200>>({ method: "GET", path: `/app/resumes/${encodeURIComponent(id)}` })).data,
  /** The PDF, rendered on request (never stored). Returns the bytes and the suggested file name. */
  resumePdf: async (id: string) => {
    const res = await send<Blob>({ method: "GET", path: `/app/resumes/${encodeURIComponent(id)}/pdf`, accept: "pdf" });
    const disposition = res.headers.get("Content-Disposition") ?? "";
    const name = /filename="?([^";]+)"?/i.exec(disposition)?.[1] ?? `resume-${id}.pdf`;
    return { blob: res.data, filename: name };
  },
};

export type Api = typeof api;
