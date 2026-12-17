import type { ComponentProps } from "react";

type Variant = "primary" | "secondary" | "danger" | "amber" | "link";
type Size = "md" | "sm";

const base =
  "inline-flex items-center justify-center gap-2 rounded-lg font-semibold whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-60";
const variants: Record<Variant, string> = {
  primary: "bg-teal text-white hover:bg-teal-dark",
  secondary: "border border-control bg-white text-ink hover:bg-head",
  amber: "border border-amber-border bg-white text-ink hover:bg-amber-wash",
  danger: "bg-danger text-white hover:bg-[#8f1c13]",
  link: "bg-transparent px-0 text-teal underline underline-offset-4 hover:text-teal-dark",
};
const sizes: Record<Size, string> = {
  md: "min-h-11 px-[18px] text-sm",
  sm: "min-h-11 px-2.5 text-[13px] font-medium",
};

export function buttonClass(variant: Variant = "secondary", size: Size = "md", extra = ""): string {
  return `${base} ${variants[variant]} ${variant === "link" ? "min-h-11 text-sm" : sizes[size]} ${extra}`;
}

export function Button({
  variant = "secondary",
  size = "md",
  className = "",
  type = "button",
  ...props
}: ComponentProps<"button"> & { variant?: Variant; size?: Size }) {
  return <button type={type} className={buttonClass(variant, size, className)} {...props} />;
}
