// Mirrors the backend responses (backend/app/main.py).

export type Lang = 'ar' | 'fr' | 'en'
export type Target = Lang | 'none'
export type Status = 'queued' | 'reading' | 'translating' | 'ready' | 'failed'

export interface Config {
  languages: Record<Lang, string>
  ai: boolean
  pdf_export: boolean
  limits: { upload_mb: number; words: number; pdf_pages: number; scanned_pages: number; keep_minutes: number }
}

export interface Segment {
  id: number
  source: string
  target: string | null
  edited: boolean
  failed: boolean
  rtl_source: boolean
  rtl_target: boolean
}

export interface Job {
  id: string
  status: Status
  filename: string
  kind: 'word' | 'pdf' | 'images'
  target: Lang | null
  translated: boolean
  source_lang: Lang | null
  done: number
  total: number
  warnings: string[]
  error: string | null
  segments?: Segment[]
}
