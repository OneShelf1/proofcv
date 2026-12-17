import type { FactExtras as Extras } from "@/lib/facts";
import { formatMetric } from "@/lib/facts";

const chip = "inline-flex items-center rounded-full px-2 py-0.5 text-xs";
const okChip = `${chip} bg-head text-ink-2`;
const flagChip = `${chip} border border-amber-border bg-amber-wash font-semibold text-amber-text`;

/**
 * The skills and numbers stored on a fact. Verifying the fact confirms these too, so they are always shown
 * next to the Verify button; any whose words are not in the fact or its evidence is marked for a closer look.
 */
export function FactExtras({
  extras,
  className = "",
  flagNote = "Verifying confirms it too, so edit it out unless it is true.",
}: {
  extras: Extras;
  className?: string;
  flagNote?: string;
}) {
  const { skills, metrics } = extras;
  if (skills.length === 0 && metrics.length === 0) return null;
  const flagged = skills.some((s) => !s.found) || metrics.some((m) => !m.found);
  return (
    <div className={`flex flex-col gap-1 ${className}`}>
      {skills.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs text-subtle">Skills:</span>
          {skills.map((s) => (
            <span key={s.item} className={s.found ? okChip : flagChip}>
              {s.item}
              {!s.found && <span className="sr-only"> (not in the words above)</span>}
              {!s.found && <span aria-hidden="true">&nbsp;?</span>}
            </span>
          ))}
        </div>
      )}
      {metrics.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs text-subtle">Numbers:</span>
          {metrics.map((m, i) => (
            <span key={i} className={m.found ? okChip : flagChip}>
              {formatMetric(m.item)}
              {!m.found && <span className="sr-only"> (not in the words above)</span>}
              {!m.found && <span aria-hidden="true">&nbsp;?</span>}
            </span>
          ))}
        </div>
      )}
      {flagged && (
        <p className="text-xs text-amber-text">
          Marked “?”: not in the words above. {flagNote}
        </p>
      )}
    </div>
  );
}
