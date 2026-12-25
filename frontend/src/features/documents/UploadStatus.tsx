import type { Job } from "@/api/contracts"
import { ProgressBar } from "@/components/ProgressBar"
import { Button } from "@/components/ui/button"
import { formatFileSize } from "@/lib/format"

export function UploadStatus({ job, file, sent, waiting, error, onRetry, onResume, resuming, resumeError, onCancel, cancelling, cancelError, onReset }: {
  job?: Job
  file?: { name: string; size: number }
  sent: number
  waiting: boolean
  error?: string
  onRetry: () => void
  onResume: () => void
  resuming: boolean
  resumeError?: string
  onCancel: () => void
  cancelling: boolean
  cancelError?: string
  onReset: () => void
}) {
  const size = job?.size ?? file?.size ?? 0
  const name = job?.name ?? file?.name ?? "PDF-документ"
  const bytes = Math.min(size, Math.max(job?.received ?? 0, sent))
  const percent = size ? Math.floor(bytes / size * 100) : 0
  const finished = job?.status === "complete" || job?.status === "error" || job?.status === "cancelled"
  const message = job?.cancel_requested ? "Останавливаем распознавание…"
    : job?.waiting_for_api ? "Ожидаем ответа API" : {
    uploading: waiting ? "Ожидаем соединения. Загрузка продолжится автоматически." : "Загружаем PDF…",
    queued: "Файл загружен. Ожидает распознавания.",
    processing: job?.current_page != null ? `Распознаём страницу ${job.current_page}…` : "Обрабатываем документ…",
    complete: "Распознавание выбранных страниц завершено.",
    cancelled: "Распознавание отменено. Готовые страницы сохранены.",
    error: job?.error ?? "Не удалось завершить распознавание.",
  }[job?.status ?? "uploading"]

  return (
    <div className="upload-status">
      <div className="flex items-start gap-3">
        <div className="small-file-mark" aria-hidden="true">PDF</div>
        <div className="min-w-0 flex-1">
          <strong className="block break-words text-base font-semibold">{name}</strong>
          <p role={job?.status === "error" ? "alert" : "status"} className="mt-1 text-sm text-muted-foreground">
            {message}
          </p>
        </div>
        <span className="font-numeric text-lg font-semibold">{percent}%</span>
      </div>
      {job?.status === "processing" && job.effective_workers !== undefined &&
        <p className="mt-2 text-xs text-muted-foreground">Текущий лимит страниц: {job.effective_workers}</p>}
      <ProgressBar value={percent} label="Прогресс загрузки PDF" className="mt-5" />
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs text-muted-foreground font-numeric">
          {formatFileSize(bytes)} из {formatFileSize(size)}
        </span>
        {(job?.status === "queued" || job?.status === "processing") &&
          <Button size="sm" variant="outline" onClick={onCancel} disabled={cancelling || job.cancel_requested}>
            Отменить сканирование
          </Button>}
        {(job?.status === "error" || job?.status === "cancelled") && job.received === job.size &&
          <Button size="sm" onClick={onResume} disabled={resuming}>Продолжить распознавание</Button>}
        {(finished || error) && <Button variant="outline" size="sm" onClick={onReset}>Другой PDF</Button>}
      </div>
      {cancelError && <p role="alert" className="mt-3 text-sm text-destructive">{cancelError}</p>}
      {resumeError && <p role="alert" className="mt-3 text-sm text-destructive">{resumeError}</p>}
      {error && !finished && <div className="mt-3 flex flex-wrap items-center gap-3">
        <p role="alert" className="text-sm text-destructive">{error}</p>
        {file && <Button size="sm" variant="outline" onClick={onRetry}>Продолжить загрузку</Button>}
      </div>}
    </div>
  )
}
