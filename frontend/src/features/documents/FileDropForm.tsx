import { useRef, useState } from "react"
import { zodResolver } from "@hookform/resolvers/zod"
import { useForm, useWatch } from "react-hook-form"
import { z } from "zod"
import { Button } from "@/components/ui/button"
import { MAX_FILE_SIZE } from "@/lib/pending-file"
import { cn } from "@/lib/utils"

const formSchema = z.object({
  mode: z.enum(["all", "custom"]),
  pages: z.string().trim().max(3000),
  workers: z.enum(["default", "1", "2", "4", "8", "16"]),
  file: z.instanceof(File, { error: "Выберите PDF-файл." })
    .refine((file) => /\.pdf$/i.test(file.name), "Выберите файл в формате PDF.")
    .refine((file) => file.size > 0 && file.size <= MAX_FILE_SIZE, "Размер PDF должен быть от 1 байта до 150 МБ."),
}).refine(
  ({ mode, pages }) => mode !== "custom"
    || /^[1-9]\d{0,8}(?:\s*-\s*[1-9]\d{0,8})?(?:\s*,\s*[1-9]\d{0,8}(?:\s*-\s*[1-9]\d{0,8})?)*$/.test(pages),
  { path: ["pages"], message: "Укажите номера и диапазоны через запятую, например 5,2,7-9." },
)

export function FileDropForm({ onFile }: { onFile: (file: File, selection: string, workers?: number) => Promise<void> }) {
  const chooser = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  const form = useForm<z.infer<typeof formSchema>>({
    resolver: zodResolver(formSchema),
    defaultValues: { mode: "all", pages: "", workers: "default" },
  })
  const mode = useWatch({ control: form.control, name: "mode" })
  const { errors, isSubmitting } = form.formState

  const choose = (file?: File) => {
    if (!file || isSubmitting) return
    form.setValue("file", file)
    void form.handleSubmit(async (values) => {
      try {
        await onFile(
          values.file,
          values.mode === "custom" ? values.pages : values.mode,
          values.workers === "default" ? undefined : Number(values.workers),
        )
      } catch (error) {
        form.setError("file", { message: error instanceof Error ? error.message : "Не удалось подготовить файл." })
      }
    })()
  }

  return (
    <form onSubmit={(event) => event.preventDefault()}>
      <div className="mb-3 grid items-start gap-3 sm:grid-cols-2">
        <label className="grid gap-1 text-sm font-medium">
          Какие страницы обработать
          <select {...form.register("mode")} className="h-10 rounded-md border bg-white px-3 text-sm focus-visible:outline-2 focus-visible:outline-ring">
            <option value="all">Все страницы</option>
            <option value="custom">Выбранные страницы</option>
          </select>
        </label>
        <label className="grid gap-1 text-sm font-medium">
          Параллельных страниц
          <select {...form.register("workers")} className="h-10 rounded-md border bg-white px-3 text-sm focus-visible:outline-2 focus-visible:outline-ring">
            <option value="default">По умолчанию</option>
            {[1, 2, 4, 8, 16].map((count) => <option key={count} value={count}>{count}</option>)}
          </select>
        </label>
        {mode === "custom" && <label className="grid gap-1 text-sm font-medium">
          Страницы в порядке обработки
          <input {...form.register("pages")} placeholder="63,2,4-6" aria-invalid={Boolean(errors.pages)}
            className="h-10 rounded-md border bg-white px-3 text-sm focus-visible:outline-2 focus-visible:outline-ring" />
          {errors.pages && <span role="alert" className="text-xs text-destructive">{errors.pages.message}</span>}
        </label>}
      </div>
      <p className="mb-3 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-950">
        <strong className="font-semibold">Внимание.</strong>{" "}
        При перегрузке API лимит параллельных страниц снизится автоматически.
      </p>
      <div
        className={cn("drop-zone", dragging && "drop-zone-active")}
        onDragOver={(event) => { event.preventDefault(); if (!isSubmitting) setDragging(true) }}
        onDragLeave={(event) => {
          if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) {
            setDragging(false)
          }
        }}
        onDrop={(event) => {
          event.preventDefault()
          setDragging(false)
          choose(event.dataTransfer.files[0])
        }}
      >
        <div className="file-illustration" aria-hidden="true"><span>PDF</span></div>
        <strong className="mt-4 text-[1.13rem] font-semibold">
          {dragging ? "Отпустите файл здесь" : "Перетащите PDF сюда"}
        </strong>
        <p className="mt-1 text-sm text-muted-foreground">Один файл размером до 150 МБ</p>
        <input
          ref={chooser}
          type="file"
          accept=".pdf,application/pdf"
          aria-label="Выбрать PDF-файл"
          hidden
          onChange={(event) => {
            choose(event.currentTarget.files?.[0])
            event.currentTarget.value = ""
          }}
        />
        <Button type="button" className="mt-4 h-10" disabled={isSubmitting} onClick={() => chooser.current?.click()}>
          {isSubmitting ? "Подготовка файла…" : "Выбрать PDF"}
        </Button>
        {errors.file?.message && <p role="alert" className="mt-3 text-sm text-destructive">{errors.file.message}</p>}
      </div>
    </form>
  )
}
