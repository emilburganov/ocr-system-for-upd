import { useState } from "react"
import { useMutation, useMutationState, useQuery, useQueryClient } from "@tanstack/react-query"
import { jobQuery, progressKey, uploadKey, uploadOptions } from "@/api/jobs"
import { RequestError } from "@/api/transport"
import { clearActiveJob, deletePendingFile, pendingFile, savePendingFile } from "@/lib/pending-file"

const pendingFileKey = (jobId: string | null) => ["pending-file", jobId]

export function useDocumentUpload(initialJob: string | null) {
  const [jobId, setJobId] = useState(initialJob)
  const client = useQueryClient()
  const upload = useMutation(uploadOptions(client))
  const uploadState = useMutationState({
    filters: {
      mutationKey: uploadKey,
      predicate: (mutation) => mutation.state.variables === jobId,
    },
    select: (mutation) => mutation.state,
  }).at(-1)
  const jobQueryState = useQuery(jobQuery(jobId ?? ""))
  const localFile = useQuery({
    queryKey: pendingFileKey(jobId),
    queryFn: async () => {
      if (!jobId) return null
      const stored = await pendingFile(jobId)
      return stored ? { name: stored.file.name, size: stored.file.size } : null
    },
    enabled: Boolean(jobId),
    retry: false,
    staleTime: Infinity,
  })
  const sentBytes = useQuery({
    queryKey: progressKey(jobId ?? ""),
    queryFn: () => 0,
    enabled: false,
  }).data ?? 0

  const job = jobQueryState.data
  const retryingAfterDisconnect = uploadState?.status === "pending"
    && uploadState.failureReason instanceof RequestError
    && [0, 408].includes(uploadState.failureReason.status)
  const waitingForConnection = Boolean(
    uploadState?.isPaused || jobQueryState.fetchStatus === "paused" || retryingAfterDisconnect,
  )
  const transferError = uploadState?.status === "error" && uploadState.error instanceof Error
    ? uploadState.error.message : undefined
  const needsLocalFile = !job || job.status === "uploading"
  const localFileUnavailable = !localFile.isPending && !localFile.data
  const jobLookupFinished = !jobQueryState.isPending || jobQueryState.isError
  const missingLocalFile = needsLocalFile && localFileUnavailable && jobLookupFinished
  const error = transferError ?? (missingLocalFile && !waitingForConnection
    ? "Файл больше не доступен в браузере. Выберите PDF заново." : undefined)

  async function start(file: File, selection: string, workers?: number) {
    const newJobId = await savePendingFile(file, selection, workers)
    client.setQueryData(pendingFileKey(newJobId), { name: file.name, size: file.size })
    setJobId(newJobId)
    upload.mutate(newJobId)
  }

  function retry() {
    if (jobId) upload.mutate(jobId)
  }

  function reset() {
    clearActiveJob()
    if (jobId) void deletePendingFile(jobId).catch(() => undefined)
    setJobId(null)
  }

  return {
    jobId, job, localFile: localFile.data ?? undefined, sentBytes, waitingForConnection,
    error, start, retry, reset,
  }
}
