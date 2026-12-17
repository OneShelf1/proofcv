import { ApiError } from "./http";

/** A user-facing message for any thrown value. Never includes request data. */
export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    const fields = err.body.fields;
    if (fields && fields.length > 0) return fields.map((f) => f.message).join(" ");
    return err.body.message;
  }
  return "Something went wrong. Try again.";
}

export function fieldError(err: unknown, field: string): string | null {
  if (err instanceof ApiError) {
    const hit = err.body.fields?.find((f) => f.field === field || f.field.endsWith(`.${field}`));
    if (hit) return hit.message;
  }
  return null;
}
