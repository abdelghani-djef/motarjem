import type { Job } from '../types'
import { CheckIcon, Spinner } from './Icons'

const NAMES = { ar: 'Arabic', fr: 'French', en: 'English' }

export function Progress({ job, onCancel }: { job: Job; onCancel: () => void }) {
  const unit = job.kind === 'images' ? 'photo' : 'page'
  const steps = [
    {
      key: 'reading',
      label: job.kind === 'word' ? 'Reading the Word file' : `Reading the ${unit}s`,
      detail: job.status === 'reading' && job.kind !== 'word' && job.total ? `${job.done} of ${job.total} ${unit}${job.total > 1 ? 's' : ''}` : '',
    },
    ...(job.target
      ? [{
          key: 'translating',
          label: `Translating into ${NAMES[job.target]}`,
          detail: job.status === 'translating' && job.total ? `${job.done} of ${job.total} passages` : '',
        }]
      : []),
    { key: 'ready', label: 'Ready to review and download', detail: '' },
  ]
  const order = ['queued', ...steps.map((s) => s.key)]
  const current = order.indexOf(job.status)
  const fraction = job.total ? job.done / job.total : 0

  return (
    <div className="rounded-2xl border border-line bg-card p-6">
      <p className="text-sm text-muted">Working on</p>
      <p className="mt-0.5 truncate text-lg font-semibold">{job.filename}</p>
      {job.status === 'queued' ? <p className="mt-3 text-sm text-muted">Waiting for a free slot: another document is being processed…</p> : null}
      <ol className="mt-5 space-y-4">
        {steps.map((step, i) => {
          const position = i + 1
          const done = current > position
          const active = current === position
          return (
            <li key={step.key} className="flex items-start gap-3">
              <span
                className={`mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full text-xs font-semibold ${
                  done ? 'bg-ok text-white' : active ? 'bg-accent text-white' : 'bg-paper text-muted'
                }`}
              >
                {done ? <CheckIcon className="h-3.5 w-3.5" /> : active ? <Spinner className="h-3 w-3" /> : position}
              </span>
              <div className="min-w-0 flex-1">
                <p className={`text-sm font-medium ${active || done ? 'text-ink' : 'text-muted'}`}>{step.label}</p>
                {active && step.detail ? (
                  <>
                    <p className="mt-0.5 text-xs text-muted tabular-nums">{step.detail}</p>
                    <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-paper">
                      <div className="h-full rounded-full bg-accent transition-all duration-500" style={{ width: `${Math.round(fraction * 100)}%` }} />
                    </div>
                  </>
                ) : null}
              </div>
            </li>
          )
        })}
      </ol>
      <p className="mt-6 text-xs text-muted">
        {job.kind === 'word'
          ? 'Long documents take a minute or two. You can leave this page open in the background.'
          : 'Each photo or scanned page takes a few seconds, up to half a minute when the free AI plan is busy. You can leave this page open in the background.'}
      </p>
      <button type="button" onClick={onCancel} className="mt-4 text-sm font-semibold text-muted underline-offset-2 hover:text-ink hover:underline">
        Cancel and delete
      </button>
    </div>
  )
}
