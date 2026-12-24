import { createRoot } from "react-dom/client"
import { MutationObserver, QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { uploadOptions } from "@/api/jobs"
import { activeJobId, pendingFile } from "@/lib/pending-file"
import { DocumentWorkspace } from "@/features/documents/DocumentWorkspace"
import "./styles.css"

const client = new QueryClient()
const initialJob = activeJobId()

if (initialJob) {
  void pendingFile(initialJob).then((file) => {
    if (file) return new MutationObserver(client, uploadOptions(client)).mutate(initialJob)
  }).catch(() => undefined)
}

const root = document.getElementById("root")
if (!root) throw new Error("Не найден контейнер приложения.")

createRoot(root).render(
  <QueryClientProvider client={client}>
    <DocumentWorkspace initialJob={initialJob} />
  </QueryClientProvider>
)
