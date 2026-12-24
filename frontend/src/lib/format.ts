const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 6 })
const money = new Intl.NumberFormat("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 })

export function formatFileSize(bytes: number) {
  if (bytes < 1024) return `${bytes} Б`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} КБ`
  return `${(bytes / (1024 * 1024)).toFixed(1).replace(".", ",")} МБ`
}

export function formatValue(value: number | null | undefined, asMoney = false) {
  return value == null ? "—" : (asMoney ? money : number).format(value)
}
