import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import type { Job } from "@/api/contracts"
import { artifactUrl, pageQuery, restartPageOptions } from "@/api/jobs"
import { Button } from "@/components/ui/button"
import { PageDetails } from "./PageDetails"

const statusLabels = {
  pending: "Ожидает",
  processing: "Распознаётся",
  ready: "Готово",
  error: "Ошибка",
}

export function PageResults({ job }: { job?: Job }) {
  const [selected, setSelected] = useState<number | null>(null)
  const pages = job?.pages ?? []
  const selectedPage = pages.find((page) => page.number === selected && page.status === "ready")
  const pageNumber = selectedPage?.number ?? null
  const details = useQuery(pageQuery(job?.id ?? "", pageNumber, selectedPage?.version))
  const restart = useMutation(restartPageOptions(useQueryClient()))

  return (
    <section aria-labelledby="results-title" className="results-section min-w-0">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <h2 id="results-title" className="section-title">Результаты по страницам</h2>
        {job && (job.result_available || job.report_available) && (
          <div className="flex flex-wrap gap-2">
            {job.result_available && <Button asChild size="sm">
              <a href={artifactUrl(job.id, "result.json")} download>{job.validation_status === "needs_review" ? "Скачать черновик JSON" : "Скачать JSON"}</a>
            </Button>}
            {job.result_available && job.validation_status && <Button asChild size="sm" variant="outline">
              <a href={artifactUrl(job.id, "validation.json")} download>Проверка данных</a>
            </Button>}
            {job.report_available && <Button asChild size="sm" variant="outline">
              <a href={artifactUrl(job.id, "report.json")} download>Отчёт</a>
            </Button>}
          </div>
        )}
      </div>
      {job?.result_available && job.validation_status === "needs_review" &&
        <p className="mb-3 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950" role="status">
          Результат требует сверки перед импортом в CRM. Подробности в файле проверки данных.
        </p>}
      <div className="results-list" aria-live="polite">
        {pages.length === 0 && <p className="p-4 text-sm text-muted-foreground">
          Список страниц появится после загрузки PDF.
        </p>}
        {pages.map((page) => (
          <div key={page.number} className="result-entry">
            <div className="flex flex-wrap items-center gap-x-2">
              <button type="button" className="result-row min-w-[min(100%,16rem)] flex-1" disabled={page.status !== "ready"}
                aria-expanded={page.status === "ready" ? pageNumber === page.number : undefined}
                onClick={() => setSelected(pageNumber === page.number ? null : page.number)}>
                <span className="page-index font-numeric">{String(page.number).padStart(2, "0")}</span>
                <span className="min-w-0 flex-1">
                  <span className="block font-medium">Страница {page.number}</span>
                  {page.line_count !== undefined && <span className="block text-xs text-muted-foreground">
                    Позиций найдено: {page.line_count}
                  </span>}
                </span>
                <span className={`page-state page-state-${page.status}`}>
                  <span aria-hidden="true" />{statusLabels[page.status]}
                </span>
                {page.status === "ready" && <span className="row-expander" aria-hidden="true">
                  {pageNumber === page.number ? "−" : "+"}
                </span>}
              </button>
              {job && page.status === "ready" && (
                <Button size="sm" variant="outline" className="m-2"
                  disabled={job.queued_restart_page !== undefined || job.cancel_requested || restart.isPending}
                  onClick={() => restart.mutate({ id: job.id, page: page.number })}>
                  {job.queued_restart_page === page.number ? "В очереди" : "Распознать заново"}
                </Button>
              )}
            </div>
            {restart.isError && restart.variables.page === page.number &&
              <p role="alert" className="px-4 pb-2 text-sm text-destructive">{restart.error.message}</p>}
            {pageNumber === page.number && (
              <div>
                {details.data && <PageDetails key={page.version} result={details.data} jobId={job?.id ?? ""} />}
                {details.isPending && <p className="page-details text-sm">Загружаем результат…</p>}
                {details.isError && <p className="page-details text-sm text-destructive">{details.error.message}</p>}
              </div>
            )}
          </div>
        ))}
      </div>
    </section>
  )
}
