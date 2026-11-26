import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { downloadFile, errorText, saveBlob, saveSegment } from '../api'
import type { Config, Job, Segment } from '../types'
import { AlertIcon, ArrowIcon, CheckIcon, DownloadIcon, Spinner, TrashIcon } from './Icons'

const NAMES = { ar: 'Arabic', fr: 'French', en: 'English' }
const PAGE = 120

type SaveState = 'saving' | 'saved' | 'error'

interface Props {
  job: Job
  config: Config
  onNew: () => void
  onDelete: () => void
}

export function Result({ job, config, onNew, onDelete }: Props) {
  const [segments, setSegments] = useState<Segment[]>(job.segments ?? [])
  const [saveState, setSaveState] = useState<Record<number, SaveState>>({})
  const [downloading, setDownloading] = useState<'docx' | 'pdf' | null>(null)
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [onlyCheck, setOnlyCheck] = useState(false)
  const [shown, setShown] = useState(PAGE)
  const pending = useRef(new Set<Promise<void>>())

  const translating = job.translated
  const failed = segments.filter((s) => s.failed).length

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return segments.filter(
      (s) =>
        (!onlyCheck || s.failed) &&
        (!needle || s.source.toLowerCase().includes(needle) || (s.target ?? '').toLowerCase().includes(needle)),
    )
  }, [segments, query, onlyCheck])

  function edit(segment: Segment, value: string) {
    const current = segment.target ?? segment.source
    if (value === current) return
    setSegments((list) => list.map((s) => (s.id === segment.id ? { ...s, target: value, edited: true, failed: false } : s)))
    setSaveState((state) => ({ ...state, [segment.id]: 'saving' }))
    const promise = saveSegment(job.id, segment.id, value)
      .then(() => setSaveState((state) => ({ ...state, [segment.id]: 'saved' })))
      .catch(() => setSaveState((state) => ({ ...state, [segment.id]: 'error' })))
      .finally(() => pending.current.delete(promise))
    pending.current.add(promise)
  }

  async function download(format: 'docx' | 'pdf') {
    setDownloading(format)
    setError('')
    try {
      ;(document.activeElement as HTMLElement | null)?.blur() // saves the passage being edited
      await new Promise((resolve) => setTimeout(resolve, 0))
      await Promise.all([...pending.current])
      const { blob, name } = await downloadFile(job.id, format)
      saveBlob(blob, name)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setDownloading(null)
    }
  }

  const heading = translating && job.target
    ? `${job.source_lang ? NAMES[job.source_lang] : 'Original'} → ${NAMES[job.target]}`
    : `Editable text${job.source_lang ? ` (${NAMES[job.source_lang]})` : ''}`

  return (
    <div className="space-y-5">
      <div className="rounded-2xl border border-line bg-card p-5 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <p className="flex items-center gap-2 text-sm font-semibold text-ok">
              <CheckIcon className="h-4 w-4" /> Ready
            </p>
            <h2 className="mt-1 truncate text-xl font-semibold">{job.filename}</h2>
            <p className="mt-0.5 text-sm text-muted">
              {heading} · {segments.length} passage{segments.length > 1 ? 's' : ''}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => download('docx')}
              disabled={downloading !== null}
              className="inline-flex items-center gap-2 rounded-lg bg-accent px-4 py-2.5 text-sm font-semibold text-white hover:bg-accent/90 disabled:opacity-50"
            >
              {downloading === 'docx' ? <Spinner /> : <DownloadIcon className="h-4 w-4" />} Word
            </button>
            {config.pdf_export ? (
              <button
                type="button"
                onClick={() => download('pdf')}
                disabled={downloading !== null}
                className="inline-flex items-center gap-2 rounded-lg border border-line bg-card px-4 py-2.5 text-sm font-semibold hover:border-ink disabled:opacity-50"
              >
                {downloading === 'pdf' ? <Spinner /> : <DownloadIcon className="h-4 w-4" />} PDF
              </button>
            ) : null}
          </div>
        </div>
        {error ? <p className="mt-4 rounded-xl bg-bad-soft px-4 py-3 text-sm text-bad" role="alert">{error}</p> : null}
        {job.warnings.map((warning) => (
          <p key={warning} className="mt-4 flex gap-2 rounded-xl bg-warn-soft px-4 py-3 text-sm text-warn">
            <AlertIcon className="mt-0.5 h-4 w-4 shrink-0" /> {warning}
          </p>
        ))}
        <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-line pt-4 text-sm">
          <button type="button" onClick={onNew} className="inline-flex items-center gap-1.5 font-semibold text-accent hover:underline">
            Translate another document <ArrowIcon className="h-4 w-4" />
          </button>
          <button type="button" onClick={onDelete} className="inline-flex items-center gap-1.5 font-semibold text-muted hover:text-bad">
            <TrashIcon className="h-4 w-4" /> Delete from the server now
          </button>
          <span className="text-xs text-muted">Otherwise deleted automatically after {config.limits.keep_minutes} minutes.</span>
        </div>
      </div>

      <section aria-labelledby="review-title">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h3 id="review-title" className="text-lg font-semibold">Review</h3>
            <p className="text-sm text-muted">
              {translating
                ? 'Fix any passage before downloading: changes go into the Word and PDF files.'
                : 'Check the text read from your document and fix anything before downloading.'}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {failed ? (
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={onlyCheck} onChange={(e) => setOnlyCheck(e.target.checked)} className="accent-accent" />
                Only the {failed} to check
              </label>
            ) : null}
            <input
              type="search"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value)
                setShown(PAGE)
              }}
              placeholder="Search the text"
              className="w-48 rounded-lg border border-line bg-card px-3 py-2 text-sm outline-none focus:border-accent"
            />
          </div>
        </div>

        {translating ? (
          <div className="mt-4 hidden grid-cols-2 gap-4 px-4 text-xs font-semibold uppercase tracking-wide text-muted md:grid">
            <span>Original{job.source_lang ? ` · ${NAMES[job.source_lang]}` : ''}</span>
            <span>Translation{job.target ? ` · ${NAMES[job.target]}` : ''}</span>
          </div>
        ) : null}
        <ol className="mt-2 space-y-2">
          {visible.slice(0, shown).map((segment) => (
            <Row key={segment.id} segment={segment} translating={translating} state={saveState[segment.id]} onEdit={edit} />
          ))}
        </ol>
        {visible.length === 0 ? <p className="mt-6 text-center text-sm text-muted">No passage matches.</p> : null}
        {visible.length > shown ? (
          <button
            type="button"
            onClick={() => setShown(shown + PAGE)}
            className="mt-4 w-full rounded-xl border border-line bg-card py-3 text-sm font-semibold hover:border-ink"
          >
            Show {Math.min(PAGE, visible.length - shown)} more of {visible.length - shown}
          </button>
        ) : null}
      </section>
    </div>
  )
}

function Row({ segment, translating, state, onEdit }: {
  segment: Segment
  translating: boolean
  state?: SaveState
  onEdit: (segment: Segment, value: string) => void
}) {
  const value = segment.target ?? segment.source
  const [draft, setDraft] = useState(value)
  const box = useRef<HTMLTextAreaElement>(null)

  useEffect(() => setDraft(value), [value])
  useLayoutEffect(() => {
    const el = box.current
    if (el) {
      el.style.height = 'auto'
      el.style.height = `${el.scrollHeight + 2}px`
    }
  }, [draft])

  const rtlTarget = segment.target !== null ? segment.rtl_target : segment.rtl_source
  const status = state === 'saving' ? 'Saving…' : state === 'saved' ? 'Saved' : state === 'error' ? 'Not saved: check your connection' : segment.edited ? 'Edited' : ''

  return (
    <li className={`rounded-xl border bg-card p-3 ${segment.failed ? 'border-warn/60 bg-warn-soft/40' : 'border-line'}`}>
      <div className={`grid gap-3 ${translating ? 'md:grid-cols-2' : ''}`}>
        {translating ? (
          <p dir={segment.rtl_source ? 'rtl' : 'ltr'} className="whitespace-pre-wrap px-1 py-1.5 text-sm leading-relaxed text-muted">
            {segment.source}
          </p>
        ) : null}
        <div>
          <textarea
            ref={box}
            dir={rtlTarget ? 'rtl' : 'ltr'}
            value={draft}
            rows={1}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={() => onEdit(segment, draft)}
            aria-label={translating ? 'Translation' : 'Text'}
            className="block w-full resize-none overflow-hidden rounded-lg border border-transparent bg-transparent px-1 py-1.5 text-sm leading-relaxed outline-none transition hover:border-line focus:border-accent focus:bg-paper"
          />
          {segment.failed || status ? (
            <p className={`mt-1 px-1 text-xs ${state === 'error' ? 'text-bad' : segment.failed ? 'text-warn' : 'text-muted'}`}>
              {segment.failed ? 'Not translated (AI busy): kept as in the original.' : status}
            </p>
          ) : null}
        </div>
      </div>
    </li>
  )
}
