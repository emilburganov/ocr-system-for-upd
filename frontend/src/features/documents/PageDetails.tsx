import type { PageResult } from "@/api/contracts"
import { formatValue } from "@/lib/format"

export function PageDetails({ result }: { result: PageResult }) {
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
    </div>
  )
}
