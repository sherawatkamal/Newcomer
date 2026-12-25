import { CircleCheck, CircleMinus, CircleX } from "lucide-react";
import type { Grade } from "../config/metrics";

/** How the grade of a patch looks. Red for a wrong one, because the tool accepted it. */
export const GRADES: Record<Grade, { label: string; color: string; bar: string; Icon: typeof CircleCheck }> = {
  right: { label: "Right patch", color: "text-code", bar: "bg-mark-code", Icon: CircleCheck },
  wrong: { label: "Wrong patch", color: "text-fail", bar: "bg-fail", Icon: CircleX },
  none: { label: "No patch", color: "text-warn", bar: "bg-mark-warn", Icon: CircleMinus },
};
