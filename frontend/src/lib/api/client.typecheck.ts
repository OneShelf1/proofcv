/**
 * Compile-time checks that every client call resolves to the contract's schema (not `never`).
 * Fails `tsc`/`next build` if the generated types and the client drift apart. No runtime code.
 * Paths, methods, query parameters and request bodies are checked at runtime by tests/client-contract.test.mjs.
 */
import type { api } from "./client";
import type * as T from "./types";

type Equals<A, B> = (<X>() => X extends A ? 1 : 2) extends <X>() => X extends B ? 1 : 2 ? true : false;
type Expect<V extends true> = V;
type Ret<F extends (...args: never[]) => unknown> = Awaited<ReturnType<F>>;
type A = typeof api;

export type Checks = [
  Expect<Equals<Ret<A["login"]>, T.Session>>,
  Expect<Equals<Ret<A["signup"]>, T.Session>>,
  Expect<Equals<Ret<A["me"]>, T.Me>>,
  Expect<Equals<Ret<A["recordConsent"]>, T.Consent>>,
  Expect<Equals<Ret<A["meta"]>, T.AppMeta>>,
  Expect<Equals<Ret<A["importResume"]>, T.ImportResult>>,
  Expect<Equals<Ret<A["importLinkedin"]>, T.ImportResult>>,
  Expect<Equals<Ret<A["importGithub"]>, T.ImportResult>>,
  Expect<Equals<Ret<A["importBraindump"]>, T.ImportResult>>,
  Expect<Equals<Ret<A["listSources"]>, T.SourceList>>,
  Expect<Equals<Ret<A["listFacts"]>, T.FactList>>,
  Expect<Equals<Ret<A["createFact"]>, T.Fact>>,
  Expect<Equals<Ret<A["updateFact"]>, T.Fact>>,
  Expect<Equals<Ret<A["verifyFact"]>, T.Fact>>,
  Expect<Equals<Ret<A["rejectFact"]>, T.Fact>>,
  Expect<Equals<Ret<A["restoreFact"]>, T.Fact>>,
  Expect<Equals<Ret<A["getContact"]>, T.ContactRecord>>,
  Expect<Equals<Ret<A["getAnswers"]>, T.Answers>>,
  Expect<Equals<Ret<A["putAnswers"]>, T.Answers>>,
  Expect<Equals<Ret<A["listKeys"]>, T.ApiKeyList>>,
  Expect<Equals<Ret<A["createKey"]>, T.ApiKeyCreated>>,
  Expect<Equals<Ret<A["listSuggestions"]>, T.SuggestionList>>,
  Expect<Equals<Ret<A["acceptSuggestion"]>, T.SuggestionDecision>>,
  Expect<Equals<Ret<A["rejectSuggestion"]>, T.SuggestionDecision>>,
  Expect<Equals<Parameters<A["createKey"]>[0], T.ApiKeyCreateRequest>>,
  Expect<Equals<Parameters<A["putAnswers"]>[0], T.AnswersUpdate>>,
  Expect<Equals<Parameters<A["createFact"]>[0], T.FactCreate>>,
  Expect<Equals<Parameters<A["acceptSuggestion"]>[1], T.SuggestionAcceptRequest>>,
];
