import { request, json } from './api'

export interface PaperProtocol { protocol_id: string; mode: string; frozen_at: number; manifest: { family: string; feed: { source: string; rights: string }; window: { start_ms: number; end_ms: number } } }
export interface PaperArm { cash: number; equity: number; position: { side: number; units: number; price: number; sl: number | null; tp: number | null } | null; order: { side: number; decision_at: number } | null }
export interface PaperAttempt {
  attempt_id: string; protocol_id: string; mode: string; status: string; reason?: string; digest: string
  /** its data touches a sealed period: only the identity is sent, every figure is empty */
  sealed?: boolean; sealed_note?: string
  last_seq: number; processed_seq: number; last_bar: number | null; last_gap: { from: number; to: number; minutes: number } | null
  arms: Partial<Record<'control' | 'bos', PaperArm>>
  segments: { no: number; rows: number; applied: number; status: string; reason: string | null; start: number; stop: number; sha256: string }[]
}
export interface PaperEvent { seq: number; ordinal: number; kind: string; arm?: string; setup?: string; status?: string; state?: string; reason?: string; price?: number; side?: number; direction?: number; sweep_end?: number; at?: number; time?: number; decision_at?: number; gross?: number; minutes?: number; to?: number; name?: string; date?: string }
export interface PaperDaily {
  days: { date: string; quality: string; d_bp: number | null; control: { equity: number; net: number } | null; bos: { equity: number; net: number } | null }[]
  summary: { valid_days: number; gap_days: number; missing_days: number; mean_d_bp: number | null; note: string }
}
export interface PaperCheck { consistent: boolean; invariants_ok: boolean; inputs: number; matched: number; first_difference: { seq: number; ordinal: number | null; kind: string; class: string; expected: unknown; actual: unknown } | null }

const base = '/paper/attempts'
/** every mutation carries its own Idempotency-Key, so a resent request has one effect */
const once = (init: RequestInit): RequestInit => ({ ...init, headers: { ...init.headers, 'Idempotency-Key': crypto.randomUUID() } })
export const paperApi = {
  protocols: () => request<PaperProtocol[]>('/paper/protocols'),
  freeze: (draft: object) => request<PaperProtocol>('/paper/protocols/freeze', once(json('POST', draft))),
  attempts: () => request<PaperAttempt[]>(base),
  create: (protocol_id: string) => request<PaperAttempt>(base, once(json('POST', { protocol_id }))),
  upload: (id: string, file: File) => {
    const body = new FormData()
    body.append('file', file)
    return request<PaperAttempt['segments'][number]>(`${base}/${id}/segments`, { method: 'POST', body })
  },
  command: (id: string, name: string, reason: string, expected_seq: number) => request<{ status: string }>(`${base}/${id}/commands`, once(json('POST', { name, reason, expected_seq }))),
  events: (id: string, after: number) => request<{ events: PaperEvent[]; next_after_seq: number | null }>(`${base}/${id}/events?limit=200&after_seq=${after}&kind=setup,bos,order,skip,fill,exit,order_cancelled,gap,command,censored,sealed`),
  daily: (id: string) => request<PaperDaily>(`${base}/${id}/daily`),
  check: (id: string) => request<PaperCheck>(`${base}/${id}/reconciliation`),
}
