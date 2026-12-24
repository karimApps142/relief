import { useEffect, useState } from 'react'
import { getClayPrompts } from './api'
import type { ClayPrompt } from './api'
import { Icon } from './icons'
import badGround from './assets/prompt-bad-ground.jpg'
import badLight from './assets/prompt-bad-light.jpg'
import goodClay from './assets/prompt-good-clay.jpg'
import goodHeight from './assets/prompt-good-height.jpg'

// Picture prompts: text to paste into ChatGPT / Nano Banana with a photo, so the result is a
// grey picture the relief engine reads well. Built-in prompts plus local-only ones. The repair
// prompt lists common faults; picking one changes the text that gets copied.

// What a good picture for the relief engine looks like, and the two most common bad ones.
const EXAMPLES = [
  { src: goodHeight, ok: true, title: 'Best', text: 'Lighter means higher. Each flat area is one even grey.' },
  { src: goodClay, ok: true, title: 'Good', text: 'Smooth grey clay with soft light from the front.' },
  { src: badLight, ok: false, title: 'Not good', text: 'Strong light from the side, black shadows.' },
  { src: badGround, ok: false, title: 'Not good', text: 'Dark outlines and a grey background.' },
]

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
  const [fault, setFault] = useState(0)
  const text = p.template && p.faults?.length ? p.template.replace('{line}', p.faults[fault].line) : p.text
  const copy = () => copyText(text).then(() => setCopied('Copied')).catch(() => setCopied('Select the text and copy it'))
    .finally(() => setTimeout(() => setCopied(''), 1800))
  return (
    <div style={{ border: '1px solid var(--hf-border)', borderRadius: 14, background: 'var(--hf-surface-1)', display: 'flex', flexDirection: 'column', flexShrink: 0 }}>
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
      {p.faults && p.faults.length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, padding: '10px 14px 0' }}>
          {p.faults.map((f, i) => (
            <button key={f.label} onClick={() => setFault(i)} aria-pressed={i === fault}
              style={{ height: 27, padding: '0 10px', borderRadius: 99, cursor: 'pointer', font: '500 11.5px var(--hf-font-sans)', border: `1px solid ${i === fault ? 'var(--hf-text-primary)' : 'var(--hf-border)'}`, background: i === fault ? 'var(--hf-fill-soft)' : 'transparent', color: i === fault ? 'var(--hf-text-primary)' : 'var(--hf-text-secondary)' }}>
              {f.label}
            </button>
          ))}
        </div>
      )}
      <pre style={{ margin: 0, padding: '12px 14px', whiteSpace: 'pre-wrap', wordBreak: 'break-word', font: '400 12.5px/1.55 var(--hf-font-sans)', color: 'var(--hf-text-secondary)', overflowY: 'auto', maxHeight: 156, userSelect: 'text' }}>{text}</pre>
    </div>
  )
}

function Examples() {
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))', gap: 10, flexShrink: 0 }}>
      {EXAMPLES.map((e) => (
        <figure key={e.text} style={{ margin: 0, display: 'flex', flexDirection: 'column', gap: 6 }}>
          <img src={e.src} alt={e.text} width={360} height={360} style={{ width: '100%', height: 'auto', display: 'block', borderRadius: 10, border: '1px solid var(--hf-border)' }} />
          <figcaption style={{ font: '400 11.5px/1.4 var(--hf-font-sans)', color: 'var(--hf-text-secondary)' }}>
            <strong style={{ display: 'flex', alignItems: 'center', gap: 5, color: e.ok ? 'var(--hf-success)' : 'var(--hf-danger)' }}>
              <Icon name={e.ok ? 'check' : 'x'} size={12} sw={3} />{e.title}
            </strong>
            {e.text}
          </figcaption>
        </figure>
      ))}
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
          <span style={{ font: '600 12.5px var(--hf-font-sans)' }}>Picture prompts</span>
          <span style={{ font: '400 11px var(--hf-font-sans)', color: 'var(--hf-text-tertiary)' }}>Text for ChatGPT / Nano Banana that turns a photo into a picture ready for carving</span>
        </span>
        <Icon name="chevronRight" size={14} />
      </button>
      {open && (
        <div onClick={() => setOpen(false)} style={{ position: 'fixed', inset: 0, zIndex: 80, background: 'rgba(0,0,0,.45)', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 24 }}>
          <div onClick={(e) => e.stopPropagation()} style={{ width: 'min(760px, 100%)', maxHeight: '88vh', display: 'flex', flexDirection: 'column', borderRadius: 18, background: 'var(--hf-bg-base)', border: '1px solid var(--hf-border)', boxShadow: '0 24px 60px rgba(0,0,0,.3)' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '16px 20px', borderBottom: '1px solid var(--hf-border)' }}>
              <strong style={{ flex: 1, fontSize: 15 }}>Picture prompts</strong>
              <button onClick={() => setOpen(false)} title="Close" style={{ width: 32, height: 32, display: 'flex', alignItems: 'center', justifyContent: 'center', borderRadius: 9, border: '1px solid var(--hf-border)', background: 'var(--hf-surface-1)', color: 'var(--hf-text-secondary)', cursor: 'pointer' }}><Icon name="x" size={15} /></button>
            </div>
            <div style={{ overflowY: 'auto', padding: 20, display: 'flex', flexDirection: 'column', gap: 14 }}>
              <ol style={{ margin: 0, paddingLeft: 18, font: '400 12.5px/1.6 var(--hf-font-sans)', color: 'var(--hf-text-secondary)' }}>
                <li>Open a new chat in Gemini (Nano Banana) or ChatGPT, attach your photo and paste one prompt.</li>
                <li>Check the result: each flat area is one even grey, the outside is black, no dark lines around shapes.</li>
                <li>If something is wrong, send the “Fix one fault” prompt in the same chat.</li>
                <li>Use the Download button (PNG, largest size, no screenshot) and load the file here.</li>
              </ol>
              <Examples />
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
