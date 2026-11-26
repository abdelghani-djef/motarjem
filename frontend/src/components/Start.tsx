import { useEffect, useRef, useState } from 'react'
import { createJob, errorText } from '../api'
import type { Config, Target } from '../types'
import { CameraIcon, CloseIcon, FileIcon, Spinner, UploadIcon } from './Icons'

type Kind = 'word' | 'pdf' | 'image'

const TARGETS: { value: Target; label: string; native: string }[] = [
  { value: 'ar', label: 'Arabic', native: 'العربية' },
  { value: 'fr', label: 'French', native: 'Français' },
  { value: 'en', label: 'English', native: 'English' },
  { value: 'none', label: 'Don’t translate', native: 'Editable text only' },
]

const SAMPLES = [
  { url: '/samples/user-guide-fr.docx', label: 'Word guide in French', target: 'ar' as Target,
    type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' },
  { url: '/samples/notice-ar.jpg', label: 'Photo of an Arabic notice', target: 'fr' as Target, type: 'image/jpeg' },
]

const ACCEPT = '.docx,.pdf,.jpg,.jpeg,.png,.webp,.heic,.heif,.tif,.tiff,image/*,application/pdf'

function kindOf(file: File): Kind | null {
  const name = file.name.toLowerCase()
  if (name.endsWith('.docx')) return 'word'
  if (name.endsWith('.pdf') || file.type === 'application/pdf') return 'pdf'
  if (file.type.startsWith('image/') || /\.(jpe?g|png|webp|heic|heif|tiff?|gif)$/.test(name)) return 'image'
  return null
}

function size(bytes: number): string {
  return bytes > 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`
}

function remembered(): Target {
  try {
    const value = localStorage.getItem('motarjem:target')
    if (value === 'ar' || value === 'fr' || value === 'en' || value === 'none') return value
  } catch {
    // storage blocked
  }
  return 'en'
}

export function Start({ config, onStarted }: { config: Config; onStarted: (id: string) => void }) {
  const [files, setFiles] = useState<File[]>([])
  const [target, setTarget] = useState<Target>(remembered)
  const [glossary, setGlossary] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [over, setOver] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)
  const cameraInput = useRef<HTMLInputElement>(null)
  const [touch] = useState(() => window.matchMedia('(pointer: coarse)').matches)

  const kind: Kind | null = files.length ? kindOf(files[0]) : null
  const limit = config.limits.scanned_pages

  useEffect(() => {
    if (kind === 'word' && target === 'none') setTarget('en')
  }, [kind, target])

  function add(list: File[]) {
    setError('')
    if (!list.length) return
    const unknown = list.find((f) => kindOf(f) === null)
    if (unknown) {
      setError(`${unknown.name} isn’t a Word file (.docx), a PDF or an image.`)
      return
    }
    const documents = list.filter((f) => kindOf(f) !== 'image')
    if (documents.length) {
      if (list.length > 1) setError('One Word or PDF file at a time: the first one was kept.')
      setFiles([documents[0]])
      return
    }
    const images = [...(kind === 'image' ? files : []), ...list]
    if (images.length > limit) setError(`Up to ${limit} photos at a time: the first ${limit} were kept.`)
    setFiles(images.slice(0, limit))
  }

  async function trySample(sample: (typeof SAMPLES)[number]) {
    setError('')
    try {
      const blob = await (await fetch(sample.url)).blob()
      setFiles([new File([blob], sample.url.split('/').pop()!, { type: sample.type })])
      setTarget(sample.target)
    } catch {
      setError('The sample could not be loaded.')
    }
  }

  async function start() {
    if (!files.length) return
    const total = files.reduce((sum, f) => sum + f.size, 0)
    if (total > config.limits.upload_mb * 1024 * 1024) {
      setError(`Files up to ${config.limits.upload_mb} MB in total, please.`)
      return
    }
    setBusy(true)
    setError('')
    try {
      localStorage.setItem('motarjem:target', target)
    } catch {
      // storage blocked
    }
    try {
      onStarted(await createJob(files, target, glossary))
    } catch (err) {
      setError(errorText(err))
      setBusy(false)
    }
  }

  return (
    <div className="space-y-5">
      <div
        onDragOver={(e) => {
          e.preventDefault()
          setOver(true)
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false)
        }}
        onDrop={(e) => {
          e.preventDefault()
          setOver(false)
          add([...e.dataTransfer.files])
        }}
        className={`rounded-2xl border-2 border-dashed px-6 py-9 text-center transition ${over ? 'border-accent bg-accent-soft' : 'border-line bg-card'}`}
      >
        <div className="mx-auto grid h-12 w-12 place-items-center rounded-xl bg-accent-soft text-accent">
          <UploadIcon className="h-6 w-6" />
        </div>
        <p className="mt-4 text-lg font-semibold">Drop a document or photos here</p>
        <p className="mt-1 text-sm text-muted">Word (.docx), PDF, or photos of pages: up to {limit} at once, in reading order.</p>
        <div className="mt-5 flex flex-wrap justify-center gap-3">
          <button
            type="button"
            onClick={() => fileInput.current?.click()}
            className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2.5 text-sm font-semibold text-white hover:bg-accent/90"
          >
            <UploadIcon className="h-4 w-4" /> Choose a file
          </button>
          {touch ? (
            <button
              type="button"
              onClick={() => cameraInput.current?.click()}
              className="inline-flex items-center gap-2 rounded-lg border border-line bg-card px-4 py-2.5 text-sm font-semibold hover:border-ink"
            >
              <CameraIcon className="h-4 w-4" /> Take a photo
            </button>
          ) : null}
        </div>
        <p className="mt-5 text-xs text-muted">
          No file at hand? Try a sample:{' '}
          {SAMPLES.map((sample, i) => (
            <span key={sample.url}>
              {i ? ' · ' : ''}
              <button type="button" onClick={() => trySample(sample)} className="font-semibold text-accent underline-offset-2 hover:underline">
                {sample.label}
              </button>
            </span>
          ))}
        </p>
        <input ref={fileInput} type="file" multiple accept={ACCEPT} className="hidden" onChange={(e) => { add([...(e.target.files ?? [])]); e.target.value = '' }} />
        <input ref={cameraInput} type="file" accept="image/*" capture="environment" className="hidden" onChange={(e) => { add([...(e.target.files ?? [])]); e.target.value = '' }} />
      </div>

      {files.length ? (
        <ul className="divide-y divide-line rounded-2xl border border-line bg-card">
          {files.map((file, i) => (
            <li key={`${file.name}-${i}`} className="flex items-center gap-3 px-4 py-3">
              <FileIcon className="h-5 w-5 shrink-0 text-muted" />
              <span className="min-w-0 flex-1 truncate text-sm font-medium">{files.length > 1 ? `${i + 1}. ` : ''}{file.name}</span>
              <span className="text-xs text-muted tabular-nums">{size(file.size)}</span>
              <button type="button" onClick={() => setFiles(files.filter((_, j) => j !== i))} className="rounded-md p-1 text-muted hover:bg-paper hover:text-ink" aria-label={`Remove ${file.name}`}>
                <CloseIcon className="h-4 w-4" />
              </button>
            </li>
          ))}
        </ul>
      ) : null}

      <fieldset>
        <legend className="text-sm font-semibold">Translate into</legend>
        <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
          {TARGETS.map((option) => {
            const disabled = option.value === 'none' && kind === 'word'
            const active = target === option.value
            return (
              <button
                key={option.value}
                type="button"
                disabled={disabled}
                onClick={() => setTarget(option.value)}
                title={disabled ? 'A Word file is already editable: choose a language.' : undefined}
                className={`rounded-xl border px-3 py-2.5 text-left transition disabled:cursor-not-allowed disabled:opacity-40 ${
                  active ? 'border-accent bg-accent-soft ring-1 ring-accent' : 'border-line bg-card hover:border-ink'
                }`}
                aria-pressed={active}
              >
                <span className="block text-sm font-semibold">{option.label}</span>
                <span className={`block text-xs text-muted ${option.value === 'ar' ? 'ar' : ''}`}>{option.native}</span>
              </button>
            )
          })}
        </div>
        <p className="mt-2 text-xs text-muted">The original language (Arabic, French or English) is detected automatically.</p>
      </fieldset>

      {target !== 'none' ? (
        <details className="rounded-2xl border border-line bg-card px-4 py-3">
          <summary className="cursor-pointer text-sm font-semibold">Glossary <span className="font-normal text-muted">(optional)</span></summary>
          <p className="mt-2 text-xs text-muted">Terms that must always be translated the same way, one per line.</p>
          <textarea
            value={glossary}
            onChange={(e) => setGlossary(e.target.value)}
            rows={4}
            maxLength={4000}
            placeholder={'devis = quotation\nfacture = invoice'}
            className="mt-2 w-full rounded-lg border border-line bg-paper px-3 py-2 font-mono text-sm outline-none focus:border-accent focus:bg-card"
          />
        </details>
      ) : null}

      {error ? <p className="rounded-xl bg-bad-soft px-4 py-3 text-sm text-bad" role="alert">{error}</p> : null}

      <button
        type="button"
        disabled={!files.length || busy}
        onClick={start}
        className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-accent px-5 py-3.5 text-base font-semibold text-white transition hover:bg-accent/90 disabled:opacity-40"
      >
        {busy ? <Spinner /> : null}
        {target === 'none' ? 'Make it editable' : `Translate into ${TARGETS.find((t) => t.value === target)?.label}`}
      </button>
    </div>
  )
}
