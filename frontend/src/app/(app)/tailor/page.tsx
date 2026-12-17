import type { Metadata } from "next";
import { TailorView } from "./TailorView";

export const metadata: Metadata = { title: "Tailor a resume" };

export default function TailorPage() {
  return <TailorView />;
}
