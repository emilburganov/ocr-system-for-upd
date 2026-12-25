import { mutationOptions, queryOptions, type QueryClient } from "@tanstack/react-query"
import { deletePendingFile, pendingFile } from "@/lib/pending-file"
import { jobSchema, pageResultSchema } from "./contracts"
import { requestJson, RequestError, uploadChunk } from "./transport"

const CHUNK_SIZE = 1024 * 1024
const jobUrl = (id: string) => `/api/jobs/${encodeURIComponent(id)}`
export const progressKey = (id: string) => ["upload-progress", id] as const
export const uploadKey = ["upload-document"] as const

const jsonPost = (body: object): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
})

export function jobQuery(id: string) {
  return queryOptions({
    queryKey: ["job", id],
    queryFn: ({ signal }) => requestJson(jobUrl(id), jobSchema, { signal }),
    enabled: Boolean(id),
    retry: false,
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === "complete" || status === "error" || status === "cancelled" ? false : 1000
    },
  })
}

export function pageQuery(id: string, page: number | null, version = 0) {
  return queryOptions({
    queryKey: ["job-page", id, page, version],
    queryFn: ({ signal }) => requestJson(`${jobUrl(id)}/pages/${page}`, pageResultSchema, { signal }),
    enabled: Boolean(id) && page !== null,
    staleTime: Infinity,
  })
}

export function pageSourceUrl(id: string, page: number, index: number) {
  return `${jobUrl(id)}/pages/${page}/sources/${index}`
}

export function artifactUrl(id: string, name: "result.json" | "report.json" | "validation.json") {
  return `${jobUrl(id)}/${name}`
}

export function uploadOptions(client: QueryClient) {
  return mutationOptions({
    mutationKey: uploadKey,
    scope: { id: "document-upload" },
    mutationFn: async (id: string) => {
      const pending = await pendingFile(id)
      if (!pending) return
      const { file, selection, workers } = pending
      const url = jobUrl(id)
      let job = await requestJson(url, jobSchema, jsonPost({ name: file.name, size: file.size, selection, workers }))
      const update = () => {
        client.setQueryData(jobQuery(id).queryKey, job)
        client.setQueryData(progressKey(id), job.received)
      }
      update()
      while (job.status === "uploading" && job.received < file.size) {
        const offset = job.received
        job = await uploadChunk(
          `${url}/content`, file.slice(offset, offset + CHUNK_SIZE), offset, jobSchema,
          (bytes) => client.setQueryData(progressKey(id), bytes),
        )
        update()
      }
      if (job.status === "uploading") {
        job = await requestJson(`${url}/start`, jobSchema, jsonPost({}))
        update()
      }
      await deletePendingFile(id).catch(() => undefined)
    },
    retry: (count, error) => error instanceof RequestError
      && (error.status === 0 || error.status === 408 || (error.status >= 500 && count < 3)),
    retryDelay: (attempt) => Math.min(1000 * 2 ** attempt, 8000),
  })
}


export function resumeOptions(client: QueryClient) {
  return mutationOptions({
    mutationFn: (id: string) => requestJson(`${jobUrl(id)}/resume`, jobSchema, { method: "POST" }),
    onSuccess: async (_job, id) => {
      await client.invalidateQueries({ queryKey: jobQuery(id).queryKey })
    },
  })
}


export function cancelOptions(client: QueryClient) {
  return mutationOptions({
    mutationFn: (id: string) => requestJson(`${jobUrl(id)}/cancel`, jobSchema, { method: "POST" }),
    onSuccess: async (_job, id) => {
      await client.invalidateQueries({ queryKey: jobQuery(id).queryKey })
    },
  })
}


export function restartPageOptions(client: QueryClient) {
  return mutationOptions({
    mutationFn: ({ id, page }: { id: string; page: number }) =>
      requestJson(`${jobUrl(id)}/pages/${page}/restart`, jobSchema, { method: "POST" }),
    onSuccess: async (_job, { id }) => {
      await client.invalidateQueries({ queryKey: jobQuery(id).queryKey })
    },
  })
}
