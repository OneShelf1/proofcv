import type { Metadata } from "next";
import { InterviewView } from "./InterviewView";

export const metadata: Metadata = { title: "Interview" };

export default function InterviewPage() {
  return <InterviewView />;
}
