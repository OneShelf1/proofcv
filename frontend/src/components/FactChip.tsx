"use client";

import { useEffect, useId, useState } from "react";
import type { Fact } from "@/lib/api/types";
import { citedFactText, shortFactId } from "@/lib/tailor";

/**
 * A citation chip: the short id of a fact a resume line rests on. Hovering or focusing it shows the fact's text
 * (a tooltip that stays while the pointer is over it and closes with Escape); a tap toggles it. Screen readers
 * get the fact text as the chip's description. The chip is 24px tall but its hit area is 44px.
 */
export function FactChip({ id, fact }: { id: string; fact: Fact | undefined }) {
  // Hover, keyboard focus and a tap are tracked apart, so the pointer leaving does not close a tooltip that
  // focus opened (and blur does not close one the pointer is over). Escape hides it until all three end.
  const [hover, setHover] = useState(false);
  const [focus, setFocus] = useState(false);
  const [pinned, setPinned] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const open = (hover || focus || pinned) && !dismissed;
  const tipId = useId();
  const short = shortFactId(id);

  // WCAG 1.4.13: a tooltip opened by hover must close with Escape even when the chip has no keyboard focus.
  useEffect(() => {
    if (!open) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setDismissed(true);
        setPinned(false);
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open]);

  const leave = (next: { hover?: boolean; focus?: boolean }) => {
    const h = next.hover ?? hover;
    const f = next.focus ?? focus;
    if (!h && !f) {
      setPinned(false);
      setDismissed(false);
    }
  };

  return (
    <span
      className="relative inline-block align-baseline"
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => {
        setHover(false);
        leave({ hover: false });
      }}
    >
      <button
        type="button"
        aria-label={`Cited fact ${short}`}
        aria-describedby={tipId}
        aria-expanded={open}
        onFocus={() => setFocus(true)}
        onBlur={() => {
          setFocus(false);
          leave({ focus: false });
        }}
        onClick={() => {
          // A tap (which also focuses) keeps it open; a second tap closes it.
          if (pinned && !dismissed) {
            setPinned(false);
            setDismissed(true);
          } else {
            setPinned(true);
            setDismissed(false);
          }
        }}
        className={`relative ml-1 inline-flex h-6 items-center rounded-md border px-1.5 font-mono text-[11px] leading-none whitespace-nowrap after:absolute after:-inset-x-1 after:-inset-y-2.5 after:content-[''] ${
          fact ? "border-teal-line bg-teal-wash text-teal-dark hover:bg-teal-tint" : "border-amber-line bg-amber-wash text-amber-text"
        }`}
      >
        {short}
      </button>
      <span
        role="tooltip"
        id={tipId}
        className={`${open ? "block" : "hidden"} absolute top-full right-0 z-30 mt-2 w-max max-w-[min(20rem,80vw)] rounded-lg border border-line bg-ink px-3 py-2 text-left text-[13px] leading-snug font-normal text-white shadow-lg`}
      >
        <span className="mb-0.5 block font-mono text-[11px] text-[#cfe5e1]">
          {fact ? `${fact.status === "verified" ? "Verified" : fact.status === "rejected" ? "Rejected since" : "Unverified"} fact ${short}` : `Fact ${short}`}
        </span>
        {citedFactText(fact)}
      </span>
    </span>
  );
}

/** Every fact id a line cites. Long lists (a skills line) show two chips and a button for the rest. */
export function Citations({ ids, facts }: { ids: string[]; facts: Map<string, Fact> }) {
  const [all, setAll] = useState(false);
  const shown = all || ids.length <= 3 ? ids : ids.slice(0, 2);
  return (
    <span className="whitespace-normal">
      <span className="sr-only">Cites: </span>
      {shown.map((id) => (
        <FactChip key={id} id={id} fact={facts.get(id)} />
      ))}
      {shown.length < ids.length && (
        <button
          type="button"
          onClick={() => setAll(true)}
          className="relative ml-1 inline-flex h-6 items-center rounded-md border border-control px-1.5 text-[11px] text-ink-2 hover:bg-head after:absolute after:-inset-x-1 after:-inset-y-2.5 after:content-['']"
        >
          +{ids.length - shown.length} facts
        </button>
      )}
    </span>
  );
}
