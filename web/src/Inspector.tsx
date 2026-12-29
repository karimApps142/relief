// The settings panel: the picture, its settings in one-line rows, and the one main button.
import { useEffect, useMemo, useRef, useState } from 'react'
import type { Studio, Upload } from './studio'
import { LIVE_FILES, isLive } from './studio'
import type { FeatureSchema, ParamSpec } from './api'
import { choiceList, fmtDur } from './api'
import { ACCEPT, Button, FilePick, HelpLabel, IconButton, NumberBox, Segmented, Select, SliderRow, Switch } from './ui'
import { Icon } from './icons'
import { effective, engineState, isVisible, labelOf, small, toolName, toolOf } from './tools'
import { CLARITY_KEYS, CLARITY_PRESETS, clarityEstimate, clarityLearn } from './estimate'
import LoraField from './LoraField'

const same = (a: any, b: any) => (typeof a === 'number' && typeof b === 'number' ? Math.abs(a - b) < 1e-9 : JSON.stringify(a) === JSON.stringify(b))

export function ParamRow({ s, f, p, onSet }: { s: Studio; f: FeatureSchema; p: ParamSpec; onSet: (p: ParamSpec, v: any) => void }) {
  const v = effective(f, s.values, p.name), label = labelOf(f.id, p), set = (x: any) => onSet(p, x)
  const choices = choiceList(p.choices)
  const help = [p.help, ...choices.filter((c) => c.desc).map((c) => `${c.label}: ${c.desc}`)].filter(Boolean).join('\n')
  if (p.control === 'lora') return <LoraField s={s} help={p.help} />
  if (p.control === 'slider') return <SliderRow label={label} help={help} value={Number(v)} min={p.min ?? 0} max={p.max ?? 1} step={p.step ?? 0.01} suffix={p.suffix} base={Number(p.default)} onChange={set} />
  if (p.control === 'switch') return <div className="row two"><HelpLabel text={label} help={help} /><Switch label={label} on={!!v} onChange={set} /></div>
  if (p.control === 'textarea') return (
    <label className="stack"><span className="lab">{label}</span>
      <textarea className="field" rows={3} value={v || ''} placeholder={p.placeholder} onChange={(e) => set(e.target.value)} />
      {p.help && <span className="hint">{p.help}</span>}</label>
  )
  if (p.control === 'stepper') return (
    <div className="row two"><HelpLabel text={label} help={help} />
      <div className="hflex" style={{ gap: 2 }}><div style={{ width: 104 }}><NumberBox label={label} value={Number(v)} min={p.min ?? 0} max={p.max ?? 2147483647} step={1} changed={v !== p.default} onChange={set} /></div>
        <IconButton icon="shuffle" label="Pick a random number" size={14} onClick={() => set(Math.floor(Math.random() * 2147483647))} /></div></div>
  )
  if (p.control === 'seg') {
    const long = choices.reduce((n, c) => n + c.label.length + 2.5, 0) > 25
    const seg = <Segmented label={label} options={choices} value={String(v)} onChange={set} />
    return long ? <div className="stack"><HelpLabel text={label} help={help} />{seg}</div> : <div className="row half"><HelpLabel text={label} help={help} />{seg}</div>
  }
  return <div className="row half"><HelpLabel text={label} help={help} /><Select label={label} options={choices} value={String(v)} onChange={set} /></div>
}

function Section({ id, title, open: first, action, children }: { id: string; title: string; open?: boolean; action?: React.ReactNode; children: React.ReactNode }) {
  const key = `relief.sec.${id}`
  const [open, setOpen] = useState(() => (localStorage.getItem(key) ?? (first ? '1' : '0')) === '1')
  return (
    <section className={`sec ${open ? '' : 'shut'}`}>
      <div className="sec-head">
        <button type="button" aria-expanded={open} onClick={() => { localStorage.setItem(key, open ? '0' : '1'); setOpen(!open) }}><Icon name="chevronDown" size={13} sw={2.2} />{title}</button>
        {open && action}
      </div>
      {open && <div className="sec-body rows">{children}</div>}
    </section>
  )
}

function InputRow({ u, title, kind, note, onFile }: { u: Upload | null; title: string; kind: keyof typeof ACCEPT; note?: string; onFile: (f: File) => void }) {
  const icon = kind === 'mesh' ? 'cube' : kind === 'audio' ? 'mic' : 'image'
  return (
    <div className="input-row">
      <span className="pic">{u && kind === 'image' ? <img src={small(u.url, 160)} alt="" /> : <Icon name={icon} size={19} sw={1.6} />}</span>
      <div className="grow"><b className="cut" title={u?.name}>{u ? u.name : title}</b><span className="hint num">{u ? note || title : note || 'Nothing chosen yet'}</span></div>
      <FilePick accept={ACCEPT[kind]} onFile={onFile} className="btn sm">{u ? 'Change' : 'Choose'}</FilePick>
    </div>
  )
}

const wanted: Record<string, number> = {}          // width in mm the user typed, kept for the next picture

/** The real size: the server counts in mm per picture point, people think in mm of wood. */
function WidthRow({ s, f, px }: { s: Studio; f: FeatureSchema; px: { w: number; h: number } | null }) {
  const p = f.params.find((x) => x.name === 'pixel_mm')!, mm = Number(effective(f, s.values, 'pixel_mm')) || 0.1
  const mesh = !!f.needs_mesh, lo = p.min ?? 0.02, hi = p.max ?? 0.5
  const set = (width: number, w: number) => s.setVal('pixel_mm', Math.max(lo, Math.min(hi, width / w)))
  useEffect(() => {                                 // a new picture keeps the width that was asked for
    if (px && wanted[f.id] && s.input?.file && !s.record) set(wanted[f.id], px.w)
  }, [px?.w, s.input?.url])
  const label = mesh ? 'Long side' : 'Width'
  if (!px) return <div className="row two"><span className="lab">{label}</span><span className="hint">after you choose a {mesh ? '3D model' : 'picture'}</span></div>
  return (
    <>
      <SliderRow label={label} suffix="mm" value={px.w * mm} min={Math.ceil(px.w * lo)} max={Math.floor(px.w * hi)} step={0.5}
        help={`Real size of the finished relief. This ${mesh ? 'model' : 'picture'} can be ${Math.ceil(px.w * lo)} to ${Math.floor(px.w * hi)} mm.${mesh ? '' : ' The height follows the picture.'}`}
        onChange={(v) => { wanted[f.id] = v; set(v, px.w) }} />
      {!mesh && <div className="row two"><span className="lab">Height</span><span className="num" style={{ color: 'var(--ink-2)', paddingRight: 5 }}>{parseFloat((px.h * mm).toFixed(1))} <small>mm</small></span></div>}
    </>
  )
}

export default function Inspector({ s, onPrompts }: { s: Studio; onPrompts: () => void }) {
  const f = s.active!, t = toolOf(f), v = s.values
  const [dims, setDims] = useState<{ w: number; h: number } | null>(null)
  // the picture's size: read from a picture the user just chose; an earlier result already knows it (no big download)
  const known = !!s.record?.meta?.input_width && !s.input?.url.startsWith('blob:')
  const url = f.needs_image && !known ? s.input?.url || '' : ''
  useEffect(() => {
    setDims(null)
    if (!url) return
    let alive = true
    const img = new Image()
    img.onload = () => { if (alive) setDims({ w: img.naturalWidth, h: img.naturalHeight }) }
    img.src = url
    return () => { alive = false }
  }, [url])
  const learned = useRef('')
  useEffect(() => {
    if (s.record?.feature === 'clarity' && s.record.job !== learned.current) { learned.current = s.record.job; clarityLearn(s.record) }
  }, [s.record])

  const onSet = (p: ParamSpec, x: any) => {
    if (f.id === 'clarity' && p.name === 'preset') Object.entries(CLARITY_PRESETS[x] || {}).forEach(([k, val]) => s.setVal(k, val))
    if (f.id === 'clarity' && CLARITY_KEYS.includes(p.name) && v.preset !== 'custom') s.setVal('preset', 'custom')
    s.setVal(p.name, x)
  }
  const shown = f.params.filter((p) => isVisible(f, v, p))
  const spec = (k: string) => shown.find((p) => p.name === k)
  // picture size in points; an older result without its picture still knows its width
  const md = /(\d+)\D+(\d+)/.exec(s.record?.meta?.dimensions || ''), mw = Number(s.record?.meta?.input_width) || 0
  const px = f.needs_mesh ? (s.input ? { w: Number(effective(f, v, 'resolution')) || 1024, h: 0 } : null) : dims || (mw && md ? { w: mw, h: Math.round((mw * +md[2]) / +md[1]) } : null)
  const row = (p: ParamSpec) => (p.name === 'pixel_mm' ? <WidthRow key={p.name} s={s} f={f} px={px} /> : <ParamRow key={p.name} s={s} f={f} p={p} onSet={onSet} />)

  // sections: from tools.ts where given; otherwise the main settings, then "More settings"
  const sections = useMemo(() => t.sections || [], [t])
  const listed = new Set(sections.flatMap((x) => x.keys))
  const loose = shown.filter((p) => !listed.has(p.name))
  const basic = loose.filter((p) => p.group === 'basic' && !(f.id === 'relief' && p.name === 'mode'))
  const extra = loose.filter((p) => p.group === 'advanced')
  const mode = f.id === 'relief' ? f.params.find((p) => p.name === 'mode') : undefined
  const modeNow = choiceList(mode?.choices).find((c) => c.value === effective(f, v, 'mode'))
  const isOff = (p: ParamSpec) => p.name !== 'pixel_mm' && !same(effective(f, v, p.name), p.default)

  // ---- the main button ----
  const rec = s.record, liveRec = isLive(rec)
  const engine = engineState(f, s.comfy)
  const missing = f.needs_mesh ? (!s.input ? 'Choose a 3D model first.' : '')
    : f.needs_image2 && (!s.input || !s.input2) ? 'Choose both pictures first.'
    : f.needs_image && !s.input ? 'Choose a picture first.'
    : t.must && !String(effective(f, v, t.must) || '').trim() ? 'Write the text first.' : ''
  const block = s.offline ? 'The GPU PC is not answering.'
    : s.running ? `${toolName(s.runId, 'Another tool')} is running. Wait for it, or stop it there.`
    : s.watching ? `${toolName(s.liveJob!.feature, s.liveJob!.name)} is running on the GPU PC. Wait until it is done.`
    : engine === 'setup' ? 'Finish the setup on the left first.' : engine === 'checking' ? 'Checking the image engine…' : missing
  const fresh = !!rec && !shown.some((p) => !(liveRec && LIVE_FILES.includes(p.name)) && rec.meta?.params?.[p.name] !== undefined && !same(rec.meta.params[p.name], effective(f, v, p.name)))
  const est = f.id === 'clarity' ? clarityEstimate(v, dims) : null
  const time = est ? `about ${fmtDur(est)}` : f.est_runtime.replace(/~/g, '').replace(/ s\b/g, ' sec').trim()
  const styleMissing = f.id === 'img2img' && effective(f, v, 'style_ref') === true && s.comfy && !(s.comfy.nodes?.krea2edit && Object.values(s.comfy.krea2_edit_models || {}).length && Object.values(s.comfy.krea2_edit_models!).every(Boolean))
  const installing = !!s.comfy?.busy && s.comfy.action === 'krea2_edit'
  const kind = f.needs_mesh ? 'mesh' as const : 'image' as const

  return (
    <aside className="insp" aria-label="Settings">
      <div className="insp-scroll">
        {(f.needs_image || f.needs_mesh) && <InputRow u={s.input} title={f.input_labels?.image || (f.needs_mesh ? '3D model' : 'Your picture')} kind={kind} note={(dims || known) && px?.h ? `${px.w} × ${px.h} points` : undefined} onFile={(x) => s.upload(x)} />}
        {f.needs_image2 && <InputRow u={s.input2} title={f.input_labels?.image2 || 'Second picture'} kind="image" onFile={(x) => s.upload(x, true)} />}
        {f.needs_audio && v.mode === 'clone' && <InputRow u={s.input} title="Voice sample" kind="audio" note={s.input ? undefined : 'About 10 seconds, one person'} onFile={(x) => s.upload(x)} />}

        {mode && (
          <div className="stack">
            <span className="lab">{labelOf(f.id, mode)}</span>
            <Segmented label="Kind of picture" options={choiceList(mode.choices)} value={String(effective(f, v, 'mode'))} onChange={(x) => onSet(mode, x)} />
            {modeNow?.desc && <span className="hint">{modeNow.desc}</span>}
            {modeNow?.value === 'clay' && <button type="button" className="link" onClick={onPrompts}>Turn a photo into a clay picture</button>}
          </div>
        )}

        {basic.length > 0 && <div className="rows">{basic.map(row)}</div>}
        {styleMissing && (
          <div className="stack card"><b>One-time setup for style reference</b><span className="hint">Downloads 457 MB to the GPU PC and restarts the image engine.</span>
            <Button size="sm" kind="copper" busy={installing} disabled={!!s.comfy?.busy} onClick={() => s.doComfy('krea2edit')}>{installing ? 'Installing…' : 'Install'}</Button>
            {installing && <span className="hint cut">{s.comfy!.log[s.comfy!.log.length - 1]}</span>}</div>
        )}
        {sections.map((sec) => {
          const ps = sec.keys.map(spec).filter(Boolean) as ParamSpec[]
          if (!ps.length) return null
          const off = ps.filter(isOff)
          return (
            <Section key={sec.id} id={`${f.id}.${sec.id}`} title={sec.title} open={sec.open}
              action={off.length > 0 && <button type="button" className="link" onClick={() => off.forEach((p) => s.setVal(p.name, p.default))}>Reset</button>}>
              {ps.map(row)}
            </Section>
          )
        })}
        {extra.length > 0 && <Section id={`${f.id}.more`} title="More settings" action={extra.some(isOff) && <button type="button" className="link" onClick={() => extra.filter(isOff).forEach((p) => s.setVal(p.name, p.default))}>Reset</button>}>{extra.map(row)}</Section>}
      </div>
      <div className="insp-foot">
        {s.runningHere
          ? <Button size="lg" onClick={s.cancel}><Icon name="stop" size={16} />Stop</Button>
          : <Button size="lg" kind={fresh ? 'plain' : 'copper'} disabled={!!block} onClick={s.generate}>{fresh ? 'Make again' : t.action}</Button>}
        <span className="why" aria-live="polite">{s.runningHere ? 'You can use other tools while this runs.' : block || (fresh && liveRec ? 'Shape, size and fine tune change the result at once.' : `Takes ${time}${rec ? '' : '. The first time is longer.'}`)}</span>
      </div>
    </aside>
  )
}
