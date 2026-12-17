/**
 * MOCK-mode PDF: a plain, single-column text PDF built in the browser, so "Download PDF" works in demo mode.
 * The real server renders with RenderCV/Typst. As there, the header comes from the contact record only at
 * render time and nothing is stored. Fictional data only.
 */
import type { Contact, Fact, Resume } from "../types";

const PAGE_W = 595; // A4 in points
const PAGE_H = 842;
const MARGIN = 50;
const MAX_CHARS = 92;

type Line = { text: string; size: number; bold?: boolean; gap?: number };

function ascii(s: string): string {
  return s
    .replace(/[–—]/g, "-")
    .replace(/[‘’]/g, "'")
    .replace(/[“”]/g, '"')
    .replace(/…/g, "...")
    .replace(/[^\x20-\x7e]/g, "");
}

function wrap(text: string, width = MAX_CHARS): string[] {
  const out: string[] = [];
  let line = "";
  for (const word of text.split(/\s+/)) {
    if ((line + " " + word).trim().length > width) {
      if (line) out.push(line);
      line = word;
    } else line = (line + " " + word).trim();
  }
  if (line) out.push(line);
  return out;
}

function esc(s: string): string {
  return s.replace(/\\/g, "\\\\").replace(/\(/g, "\\(").replace(/\)/g, "\\)");
}

export function resumeLinesForPdf(resume: Resume, contact: Contact | null, facts: Fact[]): Line[] {
  const lines: Line[] = [];
  if (contact) {
    lines.push({ text: contact.name, size: 18, bold: true });
    const reach = [contact.city, contact.phone, contact.email, contact.linkedin_url, contact.github_url, contact.portfolio_url]
      .filter(Boolean)
      .join(" | ");
    for (const l of wrap(reach, 100)) lines.push({ text: l, size: 9 });
  }
  if (resume.summary) {
    lines.push({ text: "Summary", size: 12, bold: true, gap: 10 });
    for (const l of wrap(resume.summary.text)) lines.push({ text: l, size: 10 });
  }
  const byId = new Map(facts.map((f) => [f.id, f]));
  for (const s of resume.sections) {
    lines.push({ text: s.name, size: 12, bold: true, gap: 10 });
    let lastRole = "";
    for (const b of s.bullets) {
      if (s.name === "Experience") {
        const f = b.fact_ids.map((id) => byId.get(id)).find((x) => x?.organization);
        const role = f ? [f.title, f.organization].filter(Boolean).join(", ") : "";
        if (role && role !== lastRole) {
          lines.push({ text: role, size: 10, bold: true, gap: 4 });
          lastRole = role;
        }
      }
      wrap(b.text, MAX_CHARS - 3).forEach((l, i) => lines.push({ text: `${i === 0 ? "- " : "  "}${l}`, size: 10 }));
    }
  }
  return lines.map((l) => ({ ...l, text: ascii(l.text) }));
}

/** Builds a valid PDF 1.4 file (Helvetica, one or more A4 pages) from the lines. */
export function buildPdf(lines: Line[]): Uint8Array {
  const pages: string[] = [];
  let ops: string[] = [];
  let y = PAGE_H - MARGIN;
  for (const l of lines) {
    const step = l.size * 1.35 + (l.gap ?? 0);
    if (y - step < MARGIN) {
      pages.push(ops.join("\n"));
      ops = [];
      y = PAGE_H - MARGIN;
    }
    y -= step;
    ops.push(`BT /${l.bold ? "F2" : "F1"} ${l.size} Tf ${MARGIN} ${y.toFixed(1)} Td (${esc(l.text)}) Tj ET`);
  }
  pages.push(ops.join("\n"));

  const objects: string[] = [];
  objects[1] = "<< /Type /Catalog /Pages 2 0 R >>";
  const kids = pages.map((_, i) => `${5 + i * 2} 0 R`).join(" ");
  objects[2] = `<< /Type /Pages /Kids [${kids}] /Count ${pages.length} >>`;
  objects[3] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>";
  objects[4] = "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>";
  pages.forEach((content, i) => {
    const pageObj = 5 + i * 2;
    objects[pageObj] =
      `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${PAGE_W} ${PAGE_H}] ` +
      `/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents ${pageObj + 1} 0 R >>`;
    objects[pageObj + 1] = `<< /Length ${content.length} >>\nstream\n${content}\nendstream`;
  });

  let out = "%PDF-1.4\n";
  const offsets: number[] = [];
  for (let i = 1; i < objects.length; i++) {
    offsets[i] = out.length;
    out += `${i} 0 obj\n${objects[i]}\nendobj\n`;
  }
  const xref = out.length;
  out += `xref\n0 ${objects.length}\n0000000000 65535 f \n`;
  for (let i = 1; i < objects.length; i++) out += `${String(offsets[i]).padStart(10, "0")} 00000 n \n`;
  out += `trailer\n<< /Size ${objects.length} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return new TextEncoder().encode(out);
}
