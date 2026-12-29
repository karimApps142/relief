// Shared controls. Styling lives in index.css; everything here works with keyboard and touch.
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { Choice } from './api'
import { Icon } from './icons'

type BtnProps = React.ButtonHTMLAttributes<HTMLButtonElement> & { kind?: 'plain' | 'copper' | 'red'; size?: 'sm' | 'md' | 'lg'; busy?: boolean }
export function Button({ kind = 'plain', size = 'md', busy, children, className = '', disabled, ...rest }: BtnProps) {
  return (
    <button type="button" className={`btn ${kind} ${size} ${className}`} disabled={disabled || busy} {...rest}>
      {busy && <span className="spin" />}{children}
    </button>
  )
}

export function IconButton({ icon, label, size = 17, ...rest }: { icon: string; label: string; size?: number } & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return <button type="button" className="ico" title={label} aria-label={label} {...rest}><Icon name={icon} size={size} /></button>
}

// ---- help: a setting's name shows its explanation on hover, focus or tap ----
export function HelpLabel({ text, help, id }: { text: string; help?: string; id?: string }) {
  const ref = useRef<HTMLButtonElement>(null)
  const [at, setAt] = useState<{ top: number; left: number; up: boolean } | null>(null)
  const show = () => {
    const r = ref.current?.getBoundingClientRect()
    if (!r) return
    const up = r.bottom > window.innerHeight - 150
    setAt({ top: up ? r.top - 7 : r.bottom + 6, left: Math.max(8, Math.min(r.left - 4, window.innerWidth - 282)), up })
  }
  const hide = () => setAt(null)
  useEffect(() => {
    if (!at) return
    window.addEventListener('scroll', hide, true)
    return () => window.removeEventListener('scroll', hide, true)
  }, [at])
  if (!help) return <span className="lab" id={id}>{text}</span>
  return (
    <>
      <button type="button" className="lab" id={id} ref={ref} onMouseEnter={show} onMouseLeave={hide} onFocus={show} onBlur={hide} onClick={show}>{text}</button>
      {at && createPortal(<div className="tip" role="tooltip" style={{ top: at.top, left: at.left, transform: at.up ? 'translateY(-100%)' : undefined }}>{help}</div>, document.body)}
    </>
  )
}

export function Switch({ on, onChange, label }: { on: boolean; onChange: (v: boolean) => void; label: string }) {
  return <button type="button" role="switch" className="switch" aria-checked={on} aria-label={label} onClick={() => onChange(!on)}><i /></button>
}

const places = (step: number) => Math.min(3, (String(step).split('.')[1] || '').length)
export const fmtNum = (v: number, step = 0.01) => String(parseFloat(Number(v).toFixed(Math.max(places(step), 0))))

/** One slim line: name, slider, number that can be typed. */
export function SliderRow({ label, help, value, min, max, step, suffix, base, onChange }: {
  label: string; help?: string; value: number; min: number; max: number; step: number; suffix?: string
  base?: number                    // the normal value: a changed number is marked
  onChange: (v: number) => void
}) {
  const v = Number.isFinite(value) ? value : min
  const pct = (x: number) => Math.max(0, Math.min(100, ((x - min) / (max - min || 1)) * 100))
  const zero = min < 0 && max > 0 ? pct(0) : 0                  // sliders around 0 fill from the middle
  const changed = base !== undefined && Math.abs(v - base) > step / 2
  return (
    <div className="row">
      <HelpLabel text={label} help={help} />
      <input type="range" aria-label={label} min={min} max={max} step={step} value={v}
        style={{ '--a': `${Math.min(zero, pct(v))}%`, '--b': `${Math.max(zero, pct(v))}%` } as React.CSSProperties}
        onChange={(e) => onChange(Number(e.target.value))} onDoubleClick={() => base !== undefined && onChange(base)} />
      <NumberBox label={label} value={v} min={min} max={max} step={step} suffix={suffix} changed={changed} onChange={onChange} />
    </div>
  )
}

export function NumberBox({ label, value, min, max, step, suffix, changed, onChange }: {
  label: string; value: number; min: number; max: number; step: number; suffix?: string; changed?: boolean; onChange: (v: number) => void
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const clamp = (n: number) => Math.max(min, Math.min(max, n))
  const commit = () => {
    if (draft === null) return
    const n = Number(draft.replace(',', '.'))
    if (draft.trim() && Number.isFinite(n)) onChange(clamp(n))
    setDraft(null)
  }
  return (
    <label className={`val ${changed ? 'new' : ''}`}>
      <input inputMode="decimal" aria-label={`${label}, number`} value={draft ?? fmtNum(value, step)}
        onFocus={(e) => e.target.select()} onChange={(e) => setDraft(e.target.value)} onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { commit(); (e.target as HTMLInputElement).blur() }
          if (e.key === 'Escape') setDraft(null)
          if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { e.preventDefault(); setDraft(null); onChange(clamp(Number((value + (e.key === 'ArrowUp' ? step : -step)).toFixed(6)))) }
        }} />
      {suffix && <span>{suffix.trim()}</span>}
    </label>
  )
}

export function Segmented({ options, value, onChange, label }: { options: Choice[]; value: string; onChange: (v: string) => void; label: string }) {
  return (
    <div className={`seg ${options.length > 4 ? 'many' : ''}`} role="radiogroup" aria-label={label}>
      {options.map((o) => <button key={o.value} type="button" role="radio" aria-checked={o.value === value} onClick={() => onChange(o.value)}>{o.label}</button>)}
    </div>
  )
}

export function Select({ options, value, onChange, label }: { options: Choice[]; value: string; onChange: (v: string) => void; label: string }) {
  return (
    <span className="sel">
      <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>{options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>
      <Icon name="chevronDown" size={13} sw={2} />
    </span>
  )
}

/** Closes on Esc and on a click outside. */
export function useDismiss(open: boolean, close: () => void) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') close() }
    const down = (e: PointerEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) close() }
    window.addEventListener('keydown', key); window.addEventListener('pointerdown', down)
    return () => { window.removeEventListener('keydown', key); window.removeEventListener('pointerdown', down) }
  }, [open, close])
  return ref
}

export function Popover({ button, side = 'down', align = 'right', children }: { button: (p: { onClick: () => void; 'aria-expanded': boolean }) => React.ReactNode; side?: 'up' | 'down'; align?: 'left' | 'right'; children: (close: () => void) => React.ReactNode }) {
  const [open, setOpen] = useState(false)
  const close = useRef(() => setOpen(false)).current
  const ref = useDismiss(open, close)
  return (
    <div ref={ref} style={{ position: 'relative', display: 'flex' }}>
      {button({ onClick: () => setOpen(!open), 'aria-expanded': open })}
      {open && <div className={`pop ${side} ${align}`}>{children(close)}</div>}
    </div>
  )
}

export function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  const ref = useDismiss(true, onClose)
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null
    ref.current?.focus()
    return () => before?.focus?.()
  }, [])
  return createPortal(
    <div className="scrim">
      <div className="modal" role="dialog" aria-modal="true" aria-label={title} tabIndex={-1} ref={ref} style={{ outline: 'none' }}>
        <header><h2>{title}</h2><IconButton icon="x" label="Close" onClick={onClose} /></header>
        <div className="modal-body">{children}</div>
      </div>
    </div>, document.body)
}

/** Click to choose a file, or drop one on it. */
export function FilePick({ accept, onFile, className, children }: { accept: string; onFile: (f: File) => void; className?: string; children: React.ReactNode }) {
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <button type="button" className={className} onClick={() => input.current?.click()}>{children}</button>
      <input ref={input} type="file" accept={accept} hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) onFile(f) }} />
    </>
  )
}
export const ACCEPT = { image: 'image/*', mesh: '.obj,.stl,.glb,.gltf,.ply,.off,.3mf', audio: 'audio/*' }

export function copyText(text: string): Promise<void> {
  // navigator.clipboard needs https or localhost; the box is reached over plain http
  if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text)
  return new Promise((ok, fail) => {
    const ta = document.createElement('textarea')
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0'
    document.body.appendChild(ta); ta.select()
    const done = document.execCommand('copy')
    document.body.removeChild(ta)
    done ? ok() : fail(new Error('copy blocked'))
  })
}

// The flat picture shown until the 3D view is ready (its code and its data both take time over a slow link).
export function Poster({ src }: { src: string }) {
  return <><div className="picture" style={{ pointerEvents: 'none' }}><img src={src} alt="" /></div><span className="win-tag"><span className="spin" />Loading the 3D view…</span></>
}
