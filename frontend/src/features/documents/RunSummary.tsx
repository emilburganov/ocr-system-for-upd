import type { Job } from "@/api/contracts"
import { ProgressBar } from "@/components/ProgressBar"
import { cn } from "@/lib/utils"

const recognitionSteps = {
  uploading: "waiting",
  queued: "current",
  processing: "current",
  complete: "done",
  error: "failed",
  cancelled: "waiting",
} as const satisfies Record<Job["status"], string>

export function RunSummary({ job }: { job?: Job }) {
  const readyPages = job?.pages.filter((page) => page.status === "ready").length ?? 0
  const totalPages = job?.pages.length ?? 0
  const jobStatus = job?.status ?? "uploading"
  const percent = totalPages ? readyPages / totalPages * 100 : 0
  const steps = [
    { title: "Загрузка файла", state: jobStatus === "uploading" ? "current" : "done" },
    { title: "Распознавание страниц", state: recognitionSteps[jobStatus] },
    { title: "Сборка JSON и отчёта", state: jobStatus === "complete" ? "done" : "waiting" },
  ]

  return (
    <aside className="run-summary">
      <h2 className="text-[1.04rem] font-semibold">Ход обработки</h2>
      <div className="summary-count mt-6 flex items-baseline gap-2 font-numeric">
        <span className="text-[3.55rem] leading-none tracking-[-0.09em]">{readyPages}</span>
        <span className="summary-muted text-[1.45rem]">/ {totalPages || "—"}</span>
      </div>
      <p className="summary-muted mt-2 text-sm">Страниц распознано</p>
      <ProgressBar value={percent} label="Прогресс распознавания" className="summary-progress mt-5" />
      <ol className="summary-steps">
        {steps.map((step, index) => (
          <li key={step.title} className={cn("summary-step", `summary-${step.state}`)}>
            <span className="step-number" aria-hidden="true">{step.state === "done" ? "✓" : index + 1}</span>
            <span>{step.title}</span>
          </li>
        ))}
      </ol>
    </aside>
  )
}
