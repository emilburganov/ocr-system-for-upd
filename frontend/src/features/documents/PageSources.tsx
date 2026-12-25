import { useState } from "react"
import type { PageResult } from "@/api/contracts"
import { pageSourceUrl } from "@/api/jobs"

const lineLabels: Record<string, string> = {
  line_number: "Номер позиции",
  quantity: "Количество",
  unit_okei_code: "Код ОКЕИ",
  price: "Цена без НДС",
  sum_price: "Сумма без НДС",
  vat_amount: "Сумма НДС",
  sum_price_with_vat: "Сумма с НДС",
}

function fieldLabel(path: string) {
  const match = /^lines\[(\d+)\]\.(\w+)$/.exec(path)
  if (!match) return path
  return `Строка ${Number(match[1]) + 1} · ${lineLabels[match[2]] ?? match[2]}`
}

export function PageSources({ jobId, sources }: { jobId: string; sources: PageResult["sources"] }) {
  const [selected, setSelected] = useState(0)
  const source = sources[selected]
  if (!source) return null

  return (
    <details className="mt-4 rounded-md border p-3">
      <summary className="cursor-pointer text-sm font-medium">Фрагменты скана ({sources.length})</summary>
      <label className="mt-3 grid gap-1 text-sm">
        Поле
        <select className="w-full rounded-md border bg-white px-2 py-1"
          value={selected} onChange={(event) => setSelected(Number(event.currentTarget.value))}>
          {sources.map((item, index) => (
            <option key={item.field} value={index}>{fieldLabel(item.field)} · {item.value}</option>
          ))}
        </select>
      </label>
      <p className="mt-2 text-xs text-muted-foreground">Страница {source.page}. Сверьте значение с фрагментом.</p>
      <img className="mt-2 max-w-full rounded border" loading="lazy"
        src={pageSourceUrl(jobId, source.page, selected)} alt={`Фрагмент поля «${fieldLabel(source.field)}»`} />
    </details>
  )
}
