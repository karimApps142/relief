import { useEffect, useState } from 'react'
import { getClayPrompts } from './api'
import type { ClayPrompt } from './api'
import { Icon } from './icons'

// "Clay prompts": text to paste into ChatGPT / Nano Banana with a photo, so the result is
// a grey relief image that Clay mode reads well. Built-in prompts plus local-only ones.

function copyText(text: string): Promise<void> {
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

function PromptCard({ p }: { p: ClayPrompt }) {
  const [copied, setCopied] = useState('')
  const copy = () => copyText(p.text).then(() => setCopied('Copied')).catch(() => setCopied('Select the text and copy it'))
    .finally(() => setTimeout(() => setCopied(''), 1800))
  return (
    <div style={{ border: '1px solid var(--hf-border)', borderRadius: 14, background: 'var(--hf-surface-1)', display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '12px 14px', borderBottom: '1px solid var(--hf-border-subtle)' }}>
        <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 3 }}>
          <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <strong style={{ fontSize: 14 }}>{p.name}</strong>
            <span style={{ font: '600 10px var(--hf-font-sans)', letterSpacing: '.06em', textTransform: 'uppercase', padding: '2px 7px', borderRadius: 99, background: 'var(--hf-fill-soft)', color: 'var(--hf-text-tertiary)' }}>
              {p.source === 'local' ? 'reference · this box only' : 'ours'}
            </span>
          </span>
          {p.note && <span style={{ font: '400 11.5px var(--hf-font-sans)', color: 'var(--hf-text-tertiary)', lineHeight: 1.4 }}>{p.note}</span>}
        </div>
        <button onClick={copy} style={{ flexShrink: 0, height: 32, padding: '0 12px', display: 'flex', alignItems: 'center', gap: 6, borderRadius: 9, border: '1px solid var(--hf-border)', background: 'var(--hf-surface-2)', color: 'var(--hf-text-primary)', font: '600 12px var(--hf-font-sans)', cursor: 'pointer' }}>
          <Icon name={copied === 'Copied' ? 'check' : 'copy'} size={14} />{copied || 'Copy'}
        </button>
      </div>
      <pre style={{ margin: 0, padding: '12px 14px', whiteSpace: 'pre-wrap', wordBreak: 'break-word', font: '400 12.5px/1.55 var(--hf-font-sans)', color: 'var(--hf-text-secondary)', overflowY: 'auto', maxHeight: 300, userSelect: 'text' }}>{p.text}</pre>
    </div>
  )
}

export default function ClayPrompts() {
  const [open, setOpen] = useState(false)
  const [list, setList] = useState<ClayPrompt[] | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    if (!open) return
    getClayPrompts().then(setList).catch((e) => setErr(String(e.message || e)))
  }, [open])
  return (
    <>
      <button onClick={() => setOpen(true)}
        style={{ display: 'flex', alignItems: 'center', gap: 9, padding: '10px 14px', border: '1px solid var(--hf-border)', borderRadius: 12, background: 'var(--hf-surface-1)', color: 'var(--hf-text-secondary)', cursor: 'pointer', textAlign: 'left' }}>
        <Icon name="text" size={15} />
        <span style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 2 }}>
          <span style={{ font: '600 12.5px var(--hf-font-sans)' }}>Clay prompts</span>
          <span style={{ font: '400 11px var(--hf-font-sans)', color: 'var(--hf-text-tertiary)' }}>Text for ChatGPT / Nano Banana to turn a photo into a Clay-mode image</span>
        </span>
        <Icon name="chevronRight" size={14} />
      </button>
      {open && (
        <div onClick={() => setOpen(false)} style={{ position: 'fixed', inset: 0, zIndex: 80, background: 'rgba(0,0,0,.45)', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 24 }}>
          <div onClick={(e) => e.stopPropagation()} style={{ width: 'min(760px, 100%)', maxHeight: '88vh', display: 'flex', flexDirection: 'column', borderRadius: 18, background: 'var(--hf-bg-base)', border: '1px solid var(--hf-border)', boxShadow: '0 24px 60px rgba(0,0,0,.3)' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '16px 20px', borderBottom: '1px solid var(--hf-border)' }}>
              <strong style={{ flex: 1, fontSize: 15 }}>Clay prompts</strong>
              <button onClick={() => setOpen(false)} title="Close" style={{ width: 32, height: 32, display: 'flex', alignItems: 'center', justifyContent: 'center', borderRadius: 9, border: '1px solid var(--hf-border)', background: 'var(--hf-surface-1)', color: 'var(--hf-text-secondary)', cursor: 'pointer' }}><Icon name="x" size={15} /></button>
            </div>
            <div style={{ overflowY: 'auto', padding: 20, display: 'flex', flexDirection: 'column', gap: 14 }}>
              <span style={{ font: '400 12.5px/1.5 var(--hf-font-sans)', color: 'var(--hf-text-tertiary)' }}>
                Give your photo to ChatGPT or Nano Banana with one of these prompts, download the grey image it makes, then load that here with Mode = Clay render.
              </span>
              {err && <span style={{ color: 'var(--hf-danger)', fontSize: 13 }}>Could not load prompts: {err}</span>}
              {!list && !err && <span style={{ fontSize: 13, color: 'var(--hf-text-tertiary)' }}>Loading…</span>}
              {list?.map((p) => <PromptCard key={p.source + p.id} p={p} />)}
            </div>
          </div>
        </div>
      )}
    </>
  )
}
