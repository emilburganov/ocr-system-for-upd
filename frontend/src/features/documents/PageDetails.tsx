import { PageSources } from "./PageSources"
import type { PageResult } from "@/api/contracts"
import { formatValue } from "@/lib/format"

const reviewLabels = {
  line_number: "номер позиции",
  quantity: "количество",
  unit_okei_code: "код ОКЕИ",
  price: "цена без НДС",
  sum_price: "сумма без НДС",
  vat_rate: "ставка НДС",
  vat_amount: "сумма НДС",
  sum_price_with_vat: "сумма с НДС",
}

export function PageDetails({ result, jobId }: { result: PageResult; jobId: string }) {
  const invoice = result.invoice
  const fields = [
    ["Номер УПД", invoice?.number],
    ["Дата", invoice?.invoice_date],
    ["Продавец", invoice?.vendor_name],
    ["Всего по документу", invoice?.total_amount == null ? null : `${formatValue(invoice.total_amount, true)} ₽`],
  ].filter((field) => field[1])

  return (
    <div className="page-details">
      {fields.length > 0 && <dl className="grid gap-x-6 gap-y-3 pb-4 sm:grid-cols-2">
        {fields.map(([name, value]) => <div key={name}>
          <dt className="text-xs text-muted-foreground">{name}</dt>
          <dd className="mt-0.5 break-words text-sm font-medium">{value}</dd>
        </div>)}
      </dl>}
      {result.lines.length ? (
        <div className="overflow-x-auto">
          <table className="details-table">
            <thead><tr><th>№</th><th>Наименование</th><th>Кол-во</th><th>Сумма с НДС</th></tr></thead>
            <tbody>{result.lines.map((line, index) => (
              <tr key={index}>
                <td>{line.line_number ?? "—"}</td>
                <td>{line.description || "—"}</td>
                <td>{formatValue(line.quantity)}</td>
                <td>{formatValue(line.sum_price_with_vat, true)}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      ) : <p className="text-sm text-muted-foreground">Товарные позиции не распознаны.</p>}
      {result.review_fields.length > 0 && (
        <details className="mt-4 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950" open>
          <summary className="cursor-pointer font-semibold">Требуют проверки ({result.review_fields.length})</summary>
          <ul className="mt-2 list-disc space-y-1 pl-5">
            {result.review_fields.map((item) => (
              <li key={`${item.row}-${item.field}`}>
                Строка {item.row}, {reviewLabels[item.field]} — {
                  item.reason === "cell_not_located" ? "границы ячейки не определены" : "значение не подтверждено"
                }.
              </li>
            ))}
          </ul>
        </details>
      )}
      {result.sources.length > 0 && <PageSources jobId={jobId} sources={result.sources} />}
    </div>
  )
}
