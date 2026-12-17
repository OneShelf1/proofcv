import type { Metadata } from "next";
import Link from "next/link";
import { PageHeader } from "@/components/ui/Feedback";
import { KeysSection } from "./KeysSection";
import { AnswersSection, DataSection, SuggestionsSection } from "./PrivacySections";

export const metadata: Metadata = { title: "API keys and privacy" };

export default function SettingsPage() {
  return (
    <>
      <PageHeader
        title="API keys and privacy"
        lead={
          <>
            Decide which apps can read your profile, and take your data with you or delete it. See the{" "}
            <Link href="/privacy">privacy notice</Link> for every field we store.
          </>
        }
      />
      <KeysSection />
      <div className="flex flex-wrap items-start gap-6">
        <AnswersSection />
        <SuggestionsSection />
      </div>
      <DataSection />
    </>
  );
}
