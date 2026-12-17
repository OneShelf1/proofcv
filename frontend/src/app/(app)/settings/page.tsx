import type { Metadata } from "next";
import { PageHeader } from "@/components/ui/Feedback";
import { KeysSection } from "./KeysSection";
import { AnswersSection, DataSection, SuggestionsSection } from "./PrivacySections";

export const metadata: Metadata = { title: "API keys and privacy" };

export default function SettingsPage() {
  return (
    <>
      <PageHeader
        title="API keys and privacy"
        lead="Decide which apps can read your profile, and take your data with you or delete it."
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
