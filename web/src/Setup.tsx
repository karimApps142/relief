// Shown in the window when a tool still misses parts of the image engine. One button at a time.
import type { Studio } from './studio'
import { Button } from './ui'
import { Icon } from './icons'
import { needModels, needOf, modelsReady, toolOf } from './tools'

export default function Setup({ s }: { s: Studio }) {
  const c = s.comfy!, t = toolOf(s.active!), n = needOf(s.active!, s.values)
  const node = c.installed && (!n.nodeNeeded || !!c.nodes?.[n.node]), have = modelsReady(n, c), models = needModels(n, c)
  const steps = [
    { key: 'install' as const, done: node, title: c.installed ? 'Add the missing part' : 'Install the image engine', text: c.installed ? `${t.name} needs one more part of the image engine.` : 'ComfyUI, the program that makes the pictures.', button: c.installed ? 'Add' : 'Install' },
    { key: 'download' as const, done: have, title: `Download the ${n.what}`, text: `${n.size}, ${models.filter(([, ok]) => ok).length} of ${models.length} files are there.`, button: 'Download' },
  ]
  const next = steps.find((x) => !x.done)
  return (
    <div className="center"><div className="setup">
      <div><h2>Set up “{t.name}” once</h2><p style={{ marginTop: 5 }}>This tool needs files on the GPU PC. After that it is always ready.</p></div>
      <ol>{steps.map((x, i) => {
        const busy = c.busy && c.action === x.key
        return (
          <li key={x.key} className={x.done ? 'done' : x === next ? 'next' : ''}><span className="dot">{x.done ? <Icon name="check" size={12} sw={3} /> : i + 1}</span>
            <div className="grow"><b>{x.title}</b>{x.done ? 'Done' : x.text}</div>
            {x === next && <Button size="sm" kind="copper" busy={busy} disabled={c.busy} onClick={() => s.doComfy(x.key)}>{busy ? 'Working…' : x.button}</Button>}</li>
        )
      })}</ol>
      {c.error && <p role="alert" style={{ color: '#f3a49d' }}>{c.error}</p>}
      {(c.busy || c.error) && c.log.length > 0 && <pre className="log">{c.log.slice(-6).join('\n')}</pre>}
    </div></div>
  )
}
