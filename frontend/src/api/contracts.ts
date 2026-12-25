import { z } from "zod"

export const jobSchema = z.object({
  id: z.string(),
  name: z.string(),
  size: z.number(),
  received: z.number(),
  status: z.enum(["uploading", "queued", "processing", "complete", "error", "cancelled"]),
  cancel_requested: z.boolean().default(false),
  waiting_for_api: z.boolean().default(false),
  queued_restart_page: z.number().optional(),
  effective_workers: z.number().int().optional(),
  current_page: z.number().nullable(),
  pages: z.array(z.object({
    number: z.number(),
    status: z.enum(["pending", "processing", "ready", "error"]),
    version: z.number().default(0),
    line_count: z.number().optional(),
  })),
  validation_status: z.enum(["passed", "needs_review", "partial"]).nullish(),
  result_available: z.boolean(),
  report_available: z.boolean(),
  error: z.string().nullable(),
})

const nullableText = z.string().nullable().optional()
const nullableAmount = z.number().nullable().optional()

export const pageResultSchema = z.object({
  review_fields: z.array(z.object({
    page: z.number().int(),
    row: z.number().int(),
    field: z.enum(["line_number", "quantity", "unit_okei_code", "price", "sum_price", "vat_rate", "vat_amount", "sum_price_with_vat"]),
    reason: z.enum(["cell_not_located", "value_not_confirmed"]),
  })).default([]),
  sources: z.array(z.object({
    page: z.number().int(),
    field: z.string(),
    value: z.union([z.number(), z.string()]),
    box: z.tuple([z.number(), z.number(), z.number(), z.number()]),
  })).default([]),
  invoice: z.object({
    number: nullableText,
    invoice_date: nullableText,
    vendor_name: nullableText,
    total_amount: nullableAmount,
  }).optional(),
  lines: z.array(z.object({
    line_number: nullableAmount,
    description: nullableText,
    quantity: nullableAmount,
    sum_price_with_vat: nullableAmount,
  })),
})

export type Job = z.infer<typeof jobSchema>
export type PageResult = z.infer<typeof pageResultSchema>
