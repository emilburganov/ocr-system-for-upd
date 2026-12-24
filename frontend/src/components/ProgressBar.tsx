import { cn } from "@/lib/utils"

export function ProgressBar({ value, label, className }: {
  value: number
  label: string
  className?: string
}) {
  return <progress className={cn("progress-track", className)} value={value} max={100} aria-label={label} />
}
