/** 岩样移交与试验室受理接口。 */
import { request } from './client'

export type BagLabel = {
  label_id: string
  label_no: string
  version: number
  status: string
  printed_at: string
  note: string
}

export type Acceptance = {
  acceptance_id: string
  delivery_id: string
  manifest_no: string
  scanned_label: string
  label_id: string
  label_no: string
  label_version: number
  borehole: string
  rock_sample_id: number
  rock_sample_no: string
  lab_test_id: number | null
  lab_test_no: string
  review_original_label: boolean
  reviewed_at: string | null
  reviewed_by: string
  review_note: string
  accepted_at: string
  snapshot: Record<string, unknown>
}

export type Delivery = {
  delivery_id: string
  borehole: string
  rock_sample_id: number
  rock_sample_no: string
  rock_name: string
  source_status: string
  status: string
  created_at: string
  labels: BagLabel[]
  current_label: BagLabel | null
  acceptance: Acceptance | null
}

export type ManifestItem = {
  manifest_no: string
  delivery_id: string
  borehole: string
  rock_sample_id: number
  rock_sample_no: string
  rock_name: string
  label_id: string
  label_no: string
  label_version: number
  label_status: string
}

export type Manifest = {
  manifest_no: string
  request_key: string
  created_at: string
  created_by: string
  status: string
  items: ManifestItem[]
  item_count?: number
  accepted_count?: number
  reused?: boolean
}

export type AcceptResult = {
  ok: boolean
  outcome: string
  message: string
  acceptance_id?: string
  delivery?: Delivery
  lab_test?: Record<string, string | number>
  review_original_label?: boolean
  manifest_item?: ManifestItem
  accepted_label?: BagLabel
  acceptable_label?: BagLabel
  stale_label?: BagLabel
  acceptance?: Acceptance
  candidates?: { delivery_id: string; borehole: string; rock_sample_no: string; label_no: string; label_status: string }[]
}

export type DeliveryTrace = Delivery & {
  rock_sample_record: Record<string, unknown> | null
  manifests: string[]
  lab_tests: Record<string, unknown>[]
}

async function readError(response: Response): Promise<string> {
  try {
    const body = await response.json()
    const detail = body?.detail
    if (typeof detail === 'string') return detail
    if (detail?.message) return detail.message
    return body?.message ?? `接口返回 ${response.status}`
  } catch {
    return `接口返回 ${response.status}`
  }
}

export async function listDeliveries(filters: Record<string, string> = {}): Promise<Delivery[]> {
  const query = new URLSearchParams(
    Object.fromEntries(Object.entries(filters).filter(([, value]) => value.trim())),
  )
  const response = await request(`/api/handover/deliveries?${query}`)
  if (!response.ok) throw new Error(await readError(response))
  const payload = await response.json()
  return payload.items as Delivery[]
}

export async function getDelivery(deliveryId: string): Promise<Delivery> {
  const response = await request(`/api/handover/deliveries/${encodeURIComponent(deliveryId)}`)
  if (!response.ok) throw new Error(await readError(response))
  return (await response.json()) as Delivery
}

export async function traceDelivery(deliveryId: string): Promise<DeliveryTrace> {
  const response = await request(`/api/handover/deliveries/${encodeURIComponent(deliveryId)}/trace`)
  if (!response.ok) throw new Error(await readError(response))
  return (await response.json()) as DeliveryTrace
}

export async function createManifest(payload: {
  request_key: string
  delivery_ids?: string[]
  boreholes?: string[]
  created_by?: string
}): Promise<Manifest> {
  const response = await request('/api/handover/manifests', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  if (!response.ok) throw new Error(await readError(response))
  return (await response.json()) as Manifest
}

export async function listManifests(): Promise<Manifest[]> {
  const response = await request('/api/handover/manifests')
  if (!response.ok) throw new Error(await readError(response))
  const payload = await response.json()
  return payload.items as Manifest[]
}

export async function getManifest(manifestNo: string): Promise<Manifest> {
  const response = await request(`/api/handover/manifests/${encodeURIComponent(manifestNo)}`)
  if (!response.ok) throw new Error(await readError(response))
  return (await response.json()) as Manifest
}

export async function downloadManifest(manifestNo: string): Promise<void> {
  // 下载的是已生成的清单本身；中断后重试仍取同一张，不重新按条件筛条目。
  const response = await request(`/api/handover/manifests/${encodeURIComponent(manifestNo)}/export`)
  if (!response.ok) throw new Error(await readError(response))
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `handover-${manifestNo}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function acceptSample(payload: {
  manifest_no: string
  delivery_id: string
  scanned_label: string
  borehole?: string
  reviewer?: string
  note?: string
}): Promise<AcceptResult> {
  const response = await request('/api/handover/acceptances', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  if (!response.ok) throw new Error(await readError(response))
  return (await response.json()) as AcceptResult
}

export async function reviewAcceptance(
  acceptanceId: string,
  payload: { reviewer: string; note: string; confirmed: boolean },
): Promise<Acceptance> {
  const response = await request(
    `/api/handover/acceptances/${encodeURIComponent(acceptanceId)}/review`,
    { method: 'POST', body: JSON.stringify(payload) },
  )
  if (!response.ok) throw new Error(await readError(response))
  return (await response.json()) as Acceptance
}
