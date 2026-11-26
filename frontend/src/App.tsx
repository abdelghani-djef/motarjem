import { useCallback, useEffect, useState } from 'react'
import { ApiError, DEFAULT_CONFIG, deleteJob, errorText, getConfig, getJob } from './api'
import { LockIcon, LogoMark } from './components/Icons'
import { Progress } from './components/Progress'
import { Result } from './components/Result'
import { Start } from './components/Start'
import type { Config, Job } from './types'

const KEY = 'motarjem:job'

const FEATURES = [
  {
    title: 'Keeps the layout',
    body: 'Word files keep their styles, tables, lists, headers and images: only the words change. Arabic is set right-to-left.',
  },
  {
    title: 'Reads photos and scans',
    body: 'Phone photos and scanned PDFs become editable Word documents with headings, lists and tables, translated or not.',
  },
  {
    title: 'Review, then download',
    body: 'Check every passage side by side, fix what you want, and download as Word or PDF.',
  },
]

function storedJob(): string | null {
  try {
    return sessionStorage.getItem(KEY)
  } catch {
    return null
  }
}

function storeJob(id: string | null) {
  try {
    if (id) sessionStorage.setItem(KEY, id)
    else sessionStorage.removeItem(KEY)
  } catch {
    // storage blocked: the job just won't survive a reload
  }
}

export default function App() {
  const [config, setConfig] = useState<Config>(DEFAULT_CONFIG)
  const [jobId, setJobId] = useState<string | null>(storedJob)
  const [job, setJob] = useState<Job | null>(null)
  const [lost, setLost] = useState('')

  useEffect(() => {
    getConfig().then(setConfig).catch(() => undefined)
  }, [])

  // Follow the job until it's ready or failed.
  useEffect(() => {
    if (!jobId) return
    let stopped = false
    let timer = 0
    async function poll() {
      try {
        const next = await getJob(jobId!)
        if (stopped) return
        setJob(next)
        if (next.status !== 'ready' && next.status !== 'failed') timer = window.setTimeout(poll, 1000)
      } catch (err) {
        if (stopped) return
        if (err instanceof ApiError && err.status === 404) {
          storeJob(null)
          setJobId(null)
          setJob(null)
          setLost(errorText(err))
        } else {
          timer = window.setTimeout(poll, 3000)
        }
      }
    }
    poll()
    return () => {
      stopped = true
      window.clearTimeout(timer)
    }
  }, [jobId])

  const started = useCallback((id: string) => {
    storeJob(id)
    setLost('')
    setJob(null)
    setJobId(id)
  }, [])

  const reset = useCallback((remove: boolean) => {
    if (remove && jobId) deleteJob(jobId)
    storeJob(null)
    setJobId(null)
    setJob(null)
    window.scrollTo({ top: 0 })
  }, [jobId])

  const view = !jobId ? 'start' : !job ? 'loading' : job.status === 'ready' ? 'result' : job.status === 'failed' ? 'failed' : 'progress'

  return (
    <div className="min-h-screen">
      <header className="border-b border-line bg-paper/90">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-4 px-4 py-3">
          <button type="button" onClick={() => view !== 'progress' && reset(false)} className="flex items-center gap-2.5">
            <LogoMark className="h-8 w-8" />
            <span className="text-lg font-semibold tracking-tight">Motarjem</span>
            <span className="ar hidden text-sm text-muted sm:inline">مترجم</span>
          </button>
          <span className="flex items-center gap-1.5 text-xs text-muted">
            <LockIcon className="h-3.5 w-3.5" /> Files are kept in memory only, deleted within an hour
          </span>
        </div>
      </header>

      <main className="mx-auto max-w-5xl px-4 pb-20 pt-8">
        {view === 'start' ? (
          <>
            <div className="mx-auto max-w-2xl text-center">
              <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">
                Translate documents between <span className="text-accent">Arabic</span>, French and English
              </h1>
              <p className="mt-3 text-muted">
                Word files keep their layout. Photos and scans become editable documents. Review every line, then download as
                Word or PDF.
              </p>
            </div>
            {lost ? <p className="mx-auto mt-6 max-w-2xl rounded-xl bg-warn-soft px-4 py-3 text-sm text-warn">{lost}</p> : null}
            <div className="mx-auto mt-8 max-w-2xl">
              <Start config={config} onStarted={started} />
            </div>
            <div className="mt-14 grid gap-4 sm:grid-cols-3">
              {FEATURES.map((feature) => (
                <div key={feature.title} className="rounded-2xl border border-line bg-card p-5">
                  <p className="font-semibold">{feature.title}</p>
                  <p className="mt-1.5 text-sm text-muted">{feature.body}</p>
                </div>
              ))}
            </div>
            {!config.ai ? (
              <p className="mt-6 text-center text-sm text-bad">The AI service isn’t configured on this server, so documents can’t be processed.</p>
            ) : null}
          </>
        ) : null}

        {view === 'loading' ? <p className="py-20 text-center text-muted">Loading…</p> : null}

        {view === 'progress' && job ? (
          <div className="mx-auto max-w-xl">
            <Progress job={job} onCancel={() => reset(true)} />
          </div>
        ) : null}

        {view === 'failed' && job ? (
          <div className="mx-auto max-w-xl rounded-2xl border border-line bg-card p-6">
            <p className="text-sm font-semibold text-bad">This document couldn’t be processed</p>
            <p className="mt-1 truncate text-lg font-semibold">{job.filename}</p>
            <p className="mt-3 text-sm">{job.error}</p>
            <button
              type="button"
              onClick={() => reset(true)}
              className="mt-5 rounded-lg bg-accent px-4 py-2.5 text-sm font-semibold text-white hover:bg-accent/90"
            >
              Try another document
            </button>
          </div>
        ) : null}

        {view === 'result' && job ? (
          <Result key={job.id} job={job} config={config} onNew={() => reset(false)} onDelete={() => reset(true)} />
        ) : null}
      </main>

      <footer className="border-t border-line py-6 text-center text-xs text-muted">
        Motarjem · translation by AI (Groq), PDF by LibreOffice · always check important documents before using them
      </footer>
    </div>
  )
}
