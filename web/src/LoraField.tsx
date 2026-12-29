// Own LoRAs for the picture tools: pick files that are on the GPU PC, or add a new one.
import { useEffect, useState } from 'react'
import type { Studio } from './studio'
import type { UploadProgress } from './api'
import { getLoras, uploadLora } from './api'
import { Button, IconButton, Select, SliderRow } from './ui'
import { Icon } from './icons'

type Entry = { name: string; strength: number }
const plain = (name: string) => name.replace(/\.safetensors$/i, '')

export default function LoraField({ s, help }: { s: Studio; help?: string }) {
  const [pool, setPool] = useState<string[]>([])
  const [prog, setProg] = useState<UploadProgress | null>(null)
  const [err, setErr] = useState('')
  const [over, setOver] = useState(false)
  const stack: Entry[] = Array.isArray(s.values.loras) ? s.values.loras : []
  useEffect(() => { getLoras().then(setPool) }, [])

  const set = (next: Entry[]) => s.setVal('loras', next)
  const edit = (i: number, patch: Partial<Entry>) => set(stack.map((e, k) => (k === i ? { ...e, ...patch } : e)))
  const add = async (file?: File | null) => {
    if (!file || prog) return
    if (!/\.safetensors$/i.test(file.name)) { setErr('Choose a .safetensors file.'); return }
    setErr(''); setProg({ loaded: 0, total: file.size, pct: 0, speed: 0 })
    try {
      const { saved, loras } = await uploadLora(file, setProg)
      setPool(loras); set([...stack, { name: saved, strength: 0.8 }])
    } catch (e: any) { setErr(`The file was not added: ${e.message}`) } finally { setProg(null) }
  }
  return (
    <div className="stack">
      <span className="lab">Style add-ons (LoRA)</span>
      {stack.map((e, i) => (
        <div key={i}>
          <div className="hflex"><div className="grow"><Select label="Add-on" options={(pool.includes(e.name) ? pool : [e.name, ...pool]).map((l) => ({ value: l, label: plain(l) }))} value={e.name} onChange={(v) => edit(i, { name: v })} /></div>
            <IconButton icon="x" label="Remove add-on" size={14} onClick={() => set(stack.filter((_, k) => k !== i))} /></div>
          <SliderRow label="Strength" value={e.strength} min={0} max={1.5} step={0.05} base={0.8} onChange={(v) => edit(i, { strength: v })} />
        </div>
      ))}
      <div className="hflex">
        <Button size="sm" disabled={!pool.length} onClick={() => set([...stack, { name: pool[0], strength: 0.8 }])}><Icon name="plus" size={13} />Add one</Button>
        <label className="btn sm" style={over ? { borderColor: 'var(--petrol)' } : undefined}
          onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); e.stopPropagation(); setOver(false); add(e.dataTransfer.files?.[0]) }}>
          <Icon name="upload" size={13} />{prog ? (prog.pct >= 99.5 ? 'Saving…' : `Uploading ${Math.round(prog.pct)}%`) : 'Upload file'}
          <input type="file" accept=".safetensors" className="sr" disabled={!!prog} onChange={(e) => { add(e.target.files?.[0]); e.target.value = '' }} />
        </label>
      </div>
      {prog && <><div className="bar"><i style={{ width: `${prog.pct}%` }} /></div><span className="hint num">{(prog.loaded / 1e6).toFixed(0)} of {(prog.total / 1e6).toFixed(0)} MB{prog.speed > 0 ? `, ${(prog.speed / 1e6).toFixed(1)} MB per second` : ''}</span></>}
      {err && <span className="hint err">{err}</span>}
      {help && <span className="hint">{help}</span>}
    </div>
  )
}
