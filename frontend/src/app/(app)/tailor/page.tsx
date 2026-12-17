import type { Metadata } from "next";
import { ComingSoon } from "@/components/ComingSoon";

export const metadata: Metadata = { title: "Tailor a resume" };

// Placeholder: the tailoring page is built in wave 3.
export default function TailorPage() {
  return (
    <ComingSoon
      title="Tailor a resume"
      lead="Pick a job, get a resume where every line cites a verified fact."
      body="Tailoring reorders, shortens or rephrases your verified facts for one job. A requirement you have no verified fact for goes on the gap list, never on the resume. Every resume passes the honesty checks before you can download it."
    />
  );
}
