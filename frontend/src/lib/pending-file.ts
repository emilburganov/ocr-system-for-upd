import { z } from "zod"

export const MAX_FILE_SIZE = 150 * 1024 * 1024
const ACTIVE_KEY = "upd-ocr.active"
const STORE = "uploads"
const idSchema = z.string().regex(/^[a-f0-9]{32}$/)
const pendingSchema = z.object({
  file: z.instanceof(File),
  selection: z.string(),
  workers: z.number().int().min(1).max(16).optional(),
})

function openFiles(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("upd-ocr", 1)
    request.onupgradeneeded = () => request.result.createObjectStore(STORE)
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
}

async function fileTransaction<T>(
  mode: IDBTransactionMode, operation: (store: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  const database = await openFiles()
  try {
    return await new Promise<T>((resolve, reject) => {
      const transaction = database.transaction(STORE, mode)
      const request = operation(transaction.objectStore(STORE))
      transaction.oncomplete = () => resolve(request.result)
      transaction.onabort = () => reject(transaction.error ?? new Error("Операция прервана."))
      transaction.onerror = () => reject(transaction.error ?? request.error)
    })
  } finally {
    database.close()
  }
}

export function activeJobId(): string | null {
  try {
    const parsed = idSchema.safeParse(localStorage.getItem(ACTIVE_KEY))
    return parsed.success ? parsed.data : null
  } catch {
    return null
  }
}

export function clearActiveJob() {
  localStorage.removeItem(ACTIVE_KEY)
}

export async function savePendingFile(file: File, selection: string, workers?: number) {
  const id = crypto.randomUUID().replaceAll("-", "")
  try {
    await fileTransaction("readwrite", (store) => store.put({ file, selection, workers }, id))
    localStorage.setItem(ACTIVE_KEY, id)
  } catch {
    await deletePendingFile(id).catch(() => undefined)
    throw new Error("Браузер не смог сохранить PDF для возобновления. Проверьте доступное место.")
  }
  return id
}

export async function pendingFile(id: string) {
  const value: unknown = await fileTransaction("readonly", (store) => store.get(id))
  if (value instanceof File) return { file: value, selection: "sample", workers: undefined }
  const parsed = pendingSchema.safeParse(value)
  return parsed.success ? parsed.data : null
}

export function deletePendingFile(id: string) {
  return fileTransaction("readwrite", (store) => store.delete(id))
}
