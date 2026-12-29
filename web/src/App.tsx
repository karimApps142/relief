// Page frame: menu on the left, the open tool beside it. Pictures can be dropped or pasted anywhere.
import { useEffect, useRef, useState } from 'react'
import { useStudio } from './studio'
import type { FeatureSchema } from './api'
import { GROUPS, iconOf, toolName, toolOf } from './tools'
import { Icon } from './icons'
import { IconButton } from './ui'
import Stage from './Stage'
import Inspector from './Inspector'
import System from './System'
import ClayPrompts from './ClayPrompts'
import Chat from './Chat'

const FOLD = 'relief.menuFolded'
function takes(f: FeatureSchema, file: File): boolean {
  if (f.needs_mesh) return /\.(obj|stl|glb|gltf|ply|off|3mf)$/i.test(file.name)
  if (f.needs_audio) return file.type.startsWith('audio/')
  return f.needs_image && (file.type.startsWith('image/') || /\.(png|jpe?g|webp|bmp|tiff?)$/i.test(file.name))
}

export default function App() {
  const s = useStudio(), chat = s.activeId === 'chat'
  const [slim, setSlim] = useState(() => localStorage.getItem(FOLD) === '1')
  const [nav, setNav] = useState(false)                       // phone: menu open
  const [prompts, setPrompts] = useState(false)
  const [over, setOver] = useState(false)
  const now = useRef(s); now.current = s

  useEffect(() => { document.title = s.activeId ? `${chat ? 'Chat' : toolName(s.activeId, s.active?.name || '')} · Relief Studio` : 'Relief Studio' }, [s.activeId, s.active])
  useEffect(() => {
    let depth = 0
    const give = (file?: File | null) => {
      const { active: f, input, input2, upload, addToast, runningHere } = now.current
      if (!file || !f || runningHere) return
      if (!takes(f, file)) { addToast('danger', f.needs_mesh ? 'This tool needs a 3D model (STL, OBJ, GLB or PLY).' : f.needs_image ? 'This tool needs a picture (PNG or JPG).' : 'This tool does not use a file.'); return }
      upload(file, !!f.needs_image2 && !!input && !input2)
    }
    const files = (e: DragEvent) => !!e.dataTransfer?.types.includes('Files')
    const enter = (e: DragEvent) => { if (files(e)) { depth++; setOver(true) } }
    const leave = () => { depth = Math.max(0, depth - 1); if (!depth) setOver(false) }
    const hover = (e: DragEvent) => { if (files(e)) e.preventDefault() }
    const end = () => { depth = 0; setOver(false) }
    const drop = (e: DragEvent) => { if (!files(e)) return; if (!e.defaultPrevented) give(e.dataTransfer!.files[0]); e.preventDefault() }
    const paste = (e: ClipboardEvent) => { const x = [...(e.clipboardData?.files || [])][0]; if (x) { e.preventDefault(); give(x) } }
    const key = (e: KeyboardEvent) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) (document.querySelector('.insp-foot .btn:not(:disabled)') as HTMLButtonElement | null)?.click() }
    window.addEventListener('dragenter', enter); window.addEventListener('dragleave', leave); window.addEventListener('dragover', hover)
    window.addEventListener('drop', end, true); window.addEventListener('drop', drop); window.addEventListener('paste', paste); window.addEventListener('keydown', key)
    return () => {
      window.removeEventListener('dragenter', enter); window.removeEventListener('dragleave', leave); window.removeEventListener('dragover', hover)
      window.removeEventListener('drop', end, true); window.removeEventListener('drop', drop); window.removeEventListener('paste', paste); window.removeEventListener('keydown', key)
    }
  }, [])

  const busyId = s.offline ? '' : s.running ? s.runId : s.liveJob?.feature || ''
  const pct = (s.running ? s.progress : s.live)?.percent || 0
  const y = s.system
  const item = (id: string, name: string, icon: string) => (
    <button key={id} type="button" className="tool" aria-current={s.activeId === id ? 'page' : undefined} title={slim ? name : undefined} aria-label={name}
      onClick={() => { s.select(id); setNav(false) }}><Icon name={icon} size={16} sw={1.8} /><span className="hide-slim cut">{name}</span>{busyId === id && <span className="live" title="Running" />}</button>
  )
  const fold = () => { localStorage.setItem(FOLD, slim ? '0' : '1'); setSlim(!slim) }
  return (
    <div className={`app ${slim ? 'slim' : ''} ${nav ? 'nav' : ''}`}>
      {nav && <div className="nav-scrim" onClick={() => setNav(false)} />}
      <nav className="side" aria-label="Tools">
        <div className="brand"><span style={{ color: 'var(--petrol)', display: 'flex' }}><Icon name="logo" size={21} /></span><span className="hide-slim grow">Relief Studio</span>
          <span className="fold"><IconButton icon="panel" size={16} label={slim ? 'Show the menu names' : 'Make the menu small'} onClick={fold} /></span></div>
        <div className="tools">{GROUPS.map((g) => {
          const list = s.features.filter((f) => toolOf(f).group === g)
          if (!list.length) return null
          return <div key={g}><h2>{g}</h2>{list.map((f) => item(f.id, toolOf(f).name, iconOf(f)))}{g === 'More' && item('chat', 'Chat', 'chat')}</div>
        })}</div>
        <button type="button" className="machine" onClick={() => s.setSystemOpen(true)} aria-label="About the GPU PC">
          <span className="hflex"><span className={`lamp ${s.offline ? 'bad' : busyId ? 'busy' : y ? 'ok' : ''}`} /><b className="hide-slim cut">{s.offline ? 'Not answering' : busyId ? toolName(busyId, 'Working') : y ? 'Ready' : 'Connecting…'}</b></span>
          {!s.offline && (busyId ? <><span className="hide-slim mut num">{pct ? `${pct}% done` : 'Working…'}</span><span className="bar" style={{ width: '100%' }}><i style={{ width: `${pct}%`, background: 'var(--copper)' }} /></span></>
            : y?.available && <><span className="hide-slim mut num">{y.vram_used} of {y.vram_total} GB in use</span><span className={`bar ${y.vram_percent >= 90 ? 'hot' : ''}`} style={{ width: '100%' }}><i style={{ width: `${y.vram_percent}%` }} /></span></>)}
        </button>
      </nav>
      <div className="main">
        {chat ? <Chat onMenu={() => setNav(true)} />
          : s.active ? <div className={`work ${over ? 'over' : ''}`}><Stage s={s} onMenu={() => setNav(true)} onPrompts={() => setPrompts(true)} /><Inspector key={s.activeId} s={s} onPrompts={() => setPrompts(true)} /></div>
          : <div className="window"><div className="center">{s.offline ? <><Icon name="warning" size={34} sw={1.5} /><h2>The GPU PC is not answering</h2><p>It may be asleep: move its mouse. If that does not help, run start.bat there. This page connects by itself.</p></> : <><span className="spin" /><p>Connecting…</p></>}</div></div>}
      </div>
      {s.systemOpen && <System s={s} />}
      {prompts && <ClayPrompts onClose={() => setPrompts(false)} />}
      <div className="toasts" role="status">{s.toasts.map((t) => (
        <div key={t.id} className={`toast ${t.tone}`}><Icon name={t.tone === 'danger' ? 'warning' : t.tone === 'success' ? 'check' : 'info'} size={16} sw={2.2} /><span>{t.msg}</span>
          {t.action && <button type="button" className="link" onClick={() => { t.action!.run(); s.dropToast(t.id) }}>{t.action.label}</button>}</div>
      ))}</div>
    </div>
  )
}
