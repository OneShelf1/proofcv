import type { InputHTMLAttributes, ReactNode, SelectHTMLAttributes, TextareaHTMLAttributes } from "react";

export const inputClass =
  "min-h-11 w-full rounded-lg border border-control-strong bg-white px-3 text-[15px] text-ink placeholder:text-subtle disabled:bg-head";

export function Field({
  label,
  hint,
  error,
  children,
  className = "",
}: {
  label: ReactNode;
  hint?: ReactNode;
  error?: string | null;
  children: ReactNode;
  className?: string;
}) {
  return (
    <label className={`flex flex-col gap-1.5 text-[13px] font-medium text-muted ${className}`}>
      <span>{label}</span>
      {children}
      {hint && <span className="font-normal text-subtle">{hint}</span>}
      {error && (
        <span className="font-normal text-danger" role="alert">
          {error}
        </span>
      )}
    </label>
  );
}

export function TextInput(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={`${inputClass} ${props.className ?? ""}`} />;
}

export function Select(props: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select {...props} className={`${inputClass} px-2.5 ${props.className ?? ""}`} />;
}

export function TextArea(props: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      {...props}
      className={`w-full rounded-lg border border-control-strong bg-white px-3 py-2.5 text-sm leading-normal text-ink placeholder:text-subtle ${props.className ?? ""}`}
    />
  );
}
