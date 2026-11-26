import type { Config, Job, Target } from './types'

export class ApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

// Every change carries this header; the server refuses changes without it (requests from other sites).
const HEADERS = { 'X-Requested-With': 'motarjem' }

async function call(url: string, init: RequestInit = {}): Promise<Response> {
  let response: Response
  try {
    response = await fetch(url, { ...init, headers: { ...HEADERS, ...init.headers } })
  } catch {
    throw new ApiError('Could not reach the server. Check your connection and try again.', 0)
  }
  if (!response.ok) {
    let message = `The server answered with an error (${response.status}). Please try again.`
    try {
      const body = await response.json()
      if (typeof body.error === 'string') message = body.error
    } catch {
      // not JSON
    }
    throw new ApiError(message, response.status)
  }
  return response
}

export function errorText(error: unknown): string {
  return error instanceof ApiError ? error.message : 'Something went wrong. Please try again.'
}

export const DEFAULT_CONFIG: Config = {
  languages: { ar: 'Arabic', fr: 'French', en: 'English' },
  ai: true,
  pdf_export: true,
  limits: { upload_mb: 20, words: 8000, pdf_pages: 30, scanned_pages: 10, keep_minutes: 60 },
}

export async function getConfig(): Promise<Config> {
  return (await call('/api/config')).json()
}

export async function createJob(files: File[], target: Target, glossary: string): Promise<string> {
  const form = new FormData()
  for (const file of files) form.append('files', file, file.name)
  form.append('target', target)
  form.append('glossary', glossary)
  const body = await (await call('/api/jobs', { method: 'POST', body: form })).json()
  return body.id
}

export async function getJob(id: string): Promise<Job> {
  return (await call(`/api/jobs/${encodeURIComponent(id)}`)).json()
}

export async function saveSegment(jobId: string, segmentId: number, target: string): Promise<void> {
  await call(`/api/jobs/${encodeURIComponent(jobId)}/segments/${segmentId}`, {
    method: 'PATCH',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ target }),
  })
}

export async function downloadFile(jobId: string, format: 'docx' | 'pdf'): Promise<{ blob: Blob; name: string }> {
  const response = await call(`/api/jobs/${encodeURIComponent(jobId)}/file?format=${format}`)
  const header = response.headers.get('content-disposition') ?? ''
  const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(header)
  const plain = /filename="([^"]+)"/i.exec(header)
  const name = utf8 ? decodeURIComponent(utf8[1]) : plain ? plain[1] : `document.${format}`
  return { blob: await response.blob(), name }
}

export async function deleteJob(id: string): Promise<void> {
  await call(`/api/jobs/${encodeURIComponent(id)}`, { method: 'DELETE' }).catch(() => undefined)
}

export function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 2000)
}
