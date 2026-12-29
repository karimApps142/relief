// Picture prompts: text to paste into ChatGPT or Nano Banana together with a photo, so the answer
// is a grey picture the relief engine reads well. The repair prompt has a list of common faults.
import { useEffect, useState } from 'react'
import { getClayPrompts } from './api'
import type { ClayPrompt } from './api'
import { Button, Modal, copyText } from './ui'
import { Icon } from './icons'
import badGround from './assets/prompt-bad-ground.jpg'
import badLight from './assets/prompt-bad-light.jpg'
import goodClay from './assets/prompt-good-clay.jpg'
import goodHeight from './assets/prompt-good-height.jpg'

const EXAMPLES = [
  { src: goodHeight, ok: true, title: 'Best', text: 'Lighter means higher. Each flat area is one even grey.' },
  { src: goodClay, ok: true, title: 'Good', text: 'Smooth grey clay, soft light from the front.' },
  { src: badLight, ok: false, title: 'Not good', text: 'Strong light from the side, black shadows.' },
  { src: badGround, ok: false, title: 'Not good', text: 'Dark outlines and a grey background.' },
]

export function Examples() {
  return (
    <div className="examples">
      {EXAMPLES.map((e) => (
        <figure key={e.text}>
          <img src={e.src} alt="" width={360} height={360} />
          <figcaption><b className={e.ok ? 'ok' : 'no'}><Icon name={e.ok ? 'check' : 'x'} size={12} sw={3} />{e.title}</b>{e.text}</figcaption>
        </figure>
      ))}
    </div>
  )
}

function PromptCard({ p }: { p: ClayPrompt }) {
  const [note, setNote] = useState('')
  const [fault, setFault] = useState(0)
  const text = p.template && p.faults?.length ? p.template.replace('{line}', p.faults[fault].line) : p.text
  const copy = () => copyText(text).then(() => setNote('Copied'), () => setNote('Select the text and copy it')).finally(() => setTimeout(() => setNote(''), 1800))
  return (
    <article className="prompt">
      <div className="hflex" style={{ alignItems: 'flex-start' }}>
        <div className="grow"><b>{p.name}</b>{p.source === 'local' && <span className="mut"> (reference, only on this PC)</span>}{p.note && <p className="hint">{p.note}</p>}</div>
        <Button size="sm" onClick={copy}><Icon name={note === 'Copied' ? 'check' : 'copy'} size={13} />{note || 'Copy'}</Button>
      </div>
      {!!p.faults?.length && <div className="chips">{p.faults.map((f, i) => <button key={f.label} type="button" aria-pressed={i === fault} onClick={() => setFault(i)}>{f.label}</button>)}</div>}
      <pre tabIndex={0}>{text}</pre>
    </article>
  )
}

export default function ClayPrompts({ onClose }: { onClose: () => void }) {
  const [list, setList] = useState<ClayPrompt[] | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => { getClayPrompts().then(setList).catch((e) => setErr(String(e.message || e))) }, [])
  return (
    <Modal title="Turn a photo into a clay picture" onClose={onClose}>
      <ol>
        <li>Open a new chat in ChatGPT or Gemini (Nano Banana), attach your photo and paste one prompt.</li>
        <li>Check the answer: flat areas are one even grey, the outside is black, no dark lines around shapes.</li>
        <li>If something is wrong, send the “Fix one fault” prompt in the same chat.</li>
        <li>Save it with the Download button (largest PNG, no screenshot) and drop the file here.</li>
      </ol>
      <Examples />
      {err && <p className="err">The prompts could not be loaded: {err}</p>}
      {!list && !err && <p className="mut">Loading…</p>}
      {list?.map((p) => <PromptCard key={p.source + p.id} p={p} />)}
    </Modal>
  )
}
