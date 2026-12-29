// Drawer behind the machine card: what the GPU PC is doing and which models are on it.
import { useEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import type { Studio } from './studio'
import { Button, IconButton, useDismiss } from './ui'
import { Icon } from './icons'

const LOADED: Record<string, string> = { relief: 'Relief engine', image: 'Image engine', llm: 'Chat', idle: 'Nothing' }
const Have = ({ list }: { list: Array<[string, boolean]> }) => (
  <div className="have">{list.map(([name, ok]) => <div key={name} className={ok ? '' : 'mut'}><span style={{ color: ok ? 'var(--green)' : 'var(--ink-3)' }}><Icon name={ok ? 'check' : 'download'} size={13} sw={2.4} /></span><span style={{ overflowWrap: 'anywhere' }}>{name}{ok ? '' : ' (missing)'}</span></div>)}</div>
)

export default function System({ s }: { s: Studio }) {
  const close = useRef(() => s.setSystemOpen(false)).current, ref = useDismiss(true, close)
  useEffect(() => { ref.current?.focus() }, [])
  const y = s.system, c = s.comfy
  const engine = c ? ([c.models, c.relight_models, c.hunyuan3d_models, c.clarity_models, c.qwen_edit_models, c.krea2_edit_models].flatMap((m) => Object.entries(m || {})) as Array<[string, boolean]>).filter(([k], i, a) => a.findIndex((x) => x[0] === k) === i) : []
  return createPortal(
    <div className="scrim" style={{ padding: 0 }}>
      <div className="drawer" role="dialog" aria-modal="true" aria-label="GPU PC" tabIndex={-1} ref={ref} style={{ outline: 'none' }}>
        <header><h2>GPU PC</h2><IconButton icon="x" label="Close" onClick={close} /></header>
        <div className="drawer-body">
          {y?.available ? (
            <section><h3>{y.device}</h3>
              <div className={`bar ${y.vram_percent >= 90 ? 'hot' : ''}`} style={{ margin: '2px 0 10px' }}><i style={{ width: `${y.vram_percent}%` }} /></div>
              <div className="facts"><span>Graphics memory</span><span>{y.vram_used} of {y.vram_total} GB</span><span>In memory now</span><span>{LOADED[y.resident] || y.model_loaded}</span><span>Load</span><span>{y.util}%</span>
                <span>Temperature</span><span>{y.temp} °C</span><span>Power</span><span>{y.power} W</span>{y.disk_free != null && <><span>Free disk space</span><span>{y.disk_free} GB</span></>}</div>
              <p className="hint" style={{ marginTop: 8 }}>Relief, image tools and chat share the memory. The program swaps them by itself.</p></section>
          ) : <p className="mut">{s.offline ? 'The GPU PC is not answering.' : 'No graphics card found on this PC. Reliefs are rough previews.'}</p>}
          <section><h3>Relief models</h3>{s.models?.models ? <Have list={Object.entries(s.models.models)} /> : <p className="mut">Not installed</p>}</section>
          <section><h3>Image engine: {!c ? 'checking' : c.running ? 'running' : c.installed ? 'off, starts when a tool needs it' : 'not installed'}</h3>
            {c?.installed && <Button size="sm" busy={c.busy && ['start', 'restart'].includes(c.action || '')} disabled={c.busy} onClick={() => s.doComfy(c.running ? 'restart' : 'start')} style={{ marginBottom: 10 }}>{c.running ? 'Restart it' : 'Start it now'}</Button>}
            {c?.error && <p className="err">{c.error}</p>}<Have list={engine} /></section>
        </div>
      </div>
    </div>, document.body)
}
