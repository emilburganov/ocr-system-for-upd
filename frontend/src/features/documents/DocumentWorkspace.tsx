import { useMutation, useQueryClient } from "@tanstack/react-query"
import { cancelOptions, resumeOptions } from "@/api/jobs"
import { FileDropForm } from "./FileDropForm"
import { PageResults } from "./PageResults"
import { RunSummary } from "./RunSummary"
import { UploadStatus } from "./UploadStatus"
import { useDocumentUpload } from "./useDocumentUpload"

export function DocumentWorkspace({ initialJob }: { initialJob: string | null }) {
  const { jobId, job, localFile, sentBytes, waitingForConnection, error, start, retry, reset }
    = useDocumentUpload(initialJob)
  const client = useQueryClient()
  const resume = useMutation(resumeOptions(client))
  const cancel = useMutation(cancelOptions(client))

  return (
    <>
      <header className="masthead">
        <div className="shell flex h-16 items-center justify-between gap-4">
          <div className="flex items-center gap-3 font-semibold">
            <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>
            <span>УПД / OCR</span>
          </div>
        </div>
      </header>
      <main className="shell workspace">
        <div className="intro">
          <h1>Распознавание УПД</h1>
          <p>Загрузите PDF. Позиции и реквизиты появятся по мере обработки страниц.</p>
        </div>
        <div className="workspace-grid">
          <section aria-labelledby="upload-title" className="upload-section min-w-0">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 id="upload-title" className="section-title">PDF-документ</h2>
            </div>
            {jobId ? (
              <UploadStatus
                job={job}
                file={localFile}
                sent={sentBytes}
                waiting={waitingForConnection}
                error={error}
                onRetry={retry}
                onResume={() => resume.mutate(jobId)}
                resuming={resume.isPending}
                resumeError={resume.variables === jobId ? resume.error?.message : undefined}
                onCancel={() => cancel.mutate(jobId)}
                cancelling={cancel.isPending}
                cancelError={cancel.variables === jobId ? cancel.error?.message : undefined}
                onReset={reset}
              />
            ) : <FileDropForm onFile={start} />}
          </section>
          <RunSummary job={job} />
          <PageResults key={jobId ?? "empty"} job={job} />
        </div>
      </main>
    </>
  )
}
