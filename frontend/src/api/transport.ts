import { z } from "zod"

const errorSchema = z.object({ error: z.string() })

export class RequestError extends Error {
  constructor(message: string, public readonly status: number) {
    super(message)
  }
}

function requestError(status: number, body: unknown) {
  const response = errorSchema.safeParse(body)
  return new RequestError(
    response.success ? response.data.error : `Сервер ответил с ошибкой (${status}).`, status,
  )
}

function parseResponse<T>(status: number, body: unknown, schema: z.ZodType<T>, acceptConflict = false) {
  if ((status >= 200 && status < 300) || (status === 409 && acceptConflict)) {
    const parsed = schema.safeParse(body)
    if (parsed.success) return parsed.data
  }
  throw requestError(status, body)
}

export async function requestJson<T>(url: string, schema: z.ZodType<T>, options?: RequestInit) {
  let response: Response
  try {
    response = await fetch(url, options)
  } catch (error) {
    if (options?.signal?.aborted) throw error
    throw new RequestError("Связь с сервером прервалась.", 0)
  }
  const body: unknown = await response.json().catch(() => null)
  return parseResponse(response.status, body, schema)
}

export function uploadChunk<T>(
  url: string, data: Blob, offset: number, schema: z.ZodType<T>, progress: (bytes: number) => void,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest()
    request.open("PUT", url)
    request.responseType = "json"
    request.timeout = 120_000
    request.setRequestHeader("Upload-Offset", String(offset))
    request.upload.onprogress = (event) => progress(offset + event.loaded)
    const disconnected = () => reject(new RequestError("Связь с сервером прервалась.", 0))
    request.onerror = disconnected
    request.ontimeout = disconnected
    request.onabort = disconnected
    request.onload = () => {
      try {
        resolve(parseResponse(request.status, request.response, schema, true))
      } catch (error) {
        reject(error)
      }
    }
    request.send(data)
  })
}
