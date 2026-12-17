import type { Metadata } from "next";
import { ComingSoon } from "@/components/ComingSoon";

export const metadata: Metadata = { title: "Interview" };

// Placeholder: the interview page is built in wave 3.
export default function InterviewPage() {
  return (
    <ComingSoon
      title="Interview"
      lead="One question at a time, to make vague bullets specific."
      body="The interview asks about what you did, at what scale and with what result, and keeps your own words as evidence. It never suggests a number. Each answer becomes an unverified fact for you to check."
    />
  );
}
