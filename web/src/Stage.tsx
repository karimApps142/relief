// The middle of the page: title bar with the views, the window with the work, its files, recent results.
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import type { Studio, Upload } from './studio'
import type { FeatureSchema, LiveJob, Progress, RunRecord } from './api'
import { fmtDur, relativeTime } from './api'
import { ACCEPT, Button, FilePick, IconButton, Modal, Popover, Poster, Segmented, Select } from './ui'
import { Icon } from './icons'
import { artName, effective, engineState, extOf, iconOf, kindOf, small, toolName, toolOf, homeOf } from './tools'
import { Examples } from './ClayPrompts'
import Setup from './Setup'
const ReliefViewer = lazy(() => import('./ReliefViewer'))      // three.js loads only when a 3D view is shown
const ModelViewer = lazy(() => import('./ModelViewer'))

type View = { id: string; label: string; kind: 'relief' | 'glb' | 'image' | 'audio' | 'compare'; url: string }

const ORDER = ['relief3d', 'preview3d', 'heat3d', 'model_glb', 'glb', 'svg', 'restored', 'image', 'cutout', 'heightmap', 'shaded', 'depth_16bit']
const at = (k: string) => (ORDER.indexOf(k) + 1 || 99)

export function viewsOf(rec: RunRecord, f: FeatureSchema, before: string): View[] {
  const arts = Object.entries(rec.artifacts).sort((a, b) => at(a[0]) - at(b[0])), t = toolOf(f), out: View[] = []
  for (const [k, url] of arts) {
    const kind = kindOf(url)
    if (kind === 'file' || (k === 'preview3d' && rec.artifacts.relief3d)) continue
    if (k === 'relief3d' || (k === 'preview3d' && kind === 'glb')) out.push({ id: k, label: '3D', kind: 'relief', url })
    else out.push({ id: k, label: artName(k), kind, url })
  }
  const main = out.find((x) => x.kind === 'image')
  if (t.compare && before && main) out.unshift({ id: 'compare', label: 'Before / after', kind: 'compare', url: main.url })
  if (before && f.needs_image) out.push({ id: 'before', label: f.id === 'room_mockup' ? 'Room' : 'Your picture', kind: 'image', url: before })
  return out
}

function Compare({ before, after }: { before: string; after: string }) {
  const [pos, setPos] = useState(50)
  const ref = useRef<HTMLDivElement>(null)
  const move = (x: number) => { const r = ref.current!.getBoundingClientRect(); setPos(Math.max(0, Math.min(100, ((x - r.left - 14) / (r.width - 28)) * 100))) }
  return (
    <div className="wipe" ref={ref} role="slider" tabIndex={0} aria-label="Slide between before and after" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pos)}
      onKeyDown={(e) => { if (e.key === 'ArrowLeft') setPos((p) => Math.max(0, p - 4)); if (e.key === 'ArrowRight') setPos((p) => Math.min(100, p + 4)) }}
      onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); move(e.clientX) }} onPointerMove={(e) => { if (e.buttons) move(e.clientX) }}>
      <img src={after} alt="After" draggable={false} style={{ clipPath: `inset(0 0 0 ${pos}%)` }} />
      <img src={before} alt="Before" draggable={false} style={{ clipPath: `inset(0 ${100 - pos}% 0 0)` }} />
      <span className="win-tag">Before</span><span className="win-tag" style={{ left: 'auto', right: 12 }}>After</span>
      <div className="edge" style={{ left: `calc(14px + (100% - 28px) * ${pos / 100})` }}><span><Icon name="chevronLeft" size={12} sw={2.6} /><Icon name="chevronRight" size={12} sw={2.6} /></span></div>
    </div>
  )
}

/** Progress of a run: ours, or the one another browser started. */
function RunView({ p, elapsed, f, onStop, who }: { p: Progress | null; elapsed: number; f: FeatureSchema; onStop: () => void; who?: string }) {
  const phases = p?.phases || [], idx = p?.phase_idx ?? 0, open = !!p?.open_ended
  const pct = p?.percent ?? (p?.engine === 'comfy' ? Math.round(((p.value || 0) / (p.max || 8)) * 100) : 0)
  const left = !open && pct > 3 && pct < 100 && elapsed > 4 ? (elapsed * (100 - pct)) / pct : 0
  const now = phases[idx] || (f.engine === 'comfy' && !pct ? 'Starting the image engine…' : p?.label || 'Working…')
  return (
    <div className="center"><div className="run" role="status">
      {who && <span className="mut" style={{ color: 'var(--win-ink-2)' }}>{who}</span>}
      {p?.preview && <div className="run-prev"><img src={p.preview} alt={p.preview_label || 'First result while it works'} /></div>}
      <div className="hflex" style={{ alignItems: 'flex-end', justifyContent: 'space-between' }}>
        <span className="big num">{open ? (p?.tiles_done || 0).toLocaleString() : pct ? `${pct}%` : fmtDur(Math.floor(elapsed))}</span>
        <span className="num" style={{ color: 'var(--win-ink-2)', textAlign: 'right' }}>{open ? 'drawing steps, stops when finished' : left ? `about ${fmtDur(left)} left` : ''}<br />{pct || open ? fmtDur(Math.floor(elapsed)) : ''}</span>
      </div>
      <div className={`ramp ${pct && !open ? '' : 'wait'}`}><i style={pct && !open ? { width: `${pct}%` } : undefined} /></div>
      {phases.length > 1
        ? <ol className="phases">{phases.map((x, i) => <li key={x + i} className={i < idx ? 'was' : i === idx ? 'now' : ''}><span>{i < idx ? <Icon name="check" size={13} sw={3} /> : i === idx ? <i className="live" /> : null}</span>{x}{i === idx && !open && (p?.tiles_total ?? 0) > 1 ? ` (${p?.tiles_done ?? 0} of ${p?.tiles_total})` : ''}</li>)}</ol>
        : <p>{now}</p>}
      <div><Button size="sm" onClick={onStop}><Icon name="stop" size={14} />Stop</Button></div>
    </div></div>
  )
}

function Drop({ u, title, onFile }: { u: Upload | null; title: string; onFile: (f: File) => void }) {
  const [over, setOver] = useState(false)
  return (
    <div className={`drop ${u ? 'has' : ''} ${over ? 'over' : ''}`} onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); e.stopPropagation(); setOver(false); const x = e.dataTransfer.files?.[0]; if (x) onFile(x) }}>
      {u ? <><div className="picture"><img src={small(u.url, 1200)} alt={title} /></div><span className="win-tag">{title}</span>
        <div className="win-foot"><span /><FilePick accept={ACCEPT.image} onFile={onFile} className="win-btn">Change</FilePick></div></>
        : <div className="center"><Icon name="image" size={28} sw={1.5} /><h2>{title}</h2><p>Drop a picture here</p><FilePick accept={ACCEPT.image} onFile={onFile} className="btn">Choose picture</FilePick></div>}
    </div>
  )
}

function Start({ s, f, onPrompts }: { s: Studio; f: FeatureSchema; onPrompts: () => void }) {
  const t = toolOf(f)
  if (f.needs_image2) return (
    <div className="drops">
      <Drop u={s.input} title={f.input_labels?.image || 'First picture'} onFile={(x) => s.upload(x)} />
      <Drop u={s.input2} title={f.input_labels?.image2 || 'Second picture'} onFile={(x) => s.upload(x, true)} />
    </div>
  )
  if (f.needs_image && s.input) return <><div className="picture"><img src={small(s.input.url, 1600)} alt="Your picture" /></div><span className="win-tag">Your picture</span></>
  if (f.needs_mesh && s.input) return <div className="center"><Icon name="cube" size={38} sw={1.3} /><h2>{s.input.name}</h2><p>Your 3D model is ready. Press “{t.action}”.</p></div>
  const takes = f.needs_image || f.needs_mesh
  return (
    <div className="center">
      <Icon name={takes ? 'upload' : iconOf(f)} size={34} sw={1.4} />
      <div className="vflex" style={{ gap: 6, alignItems: 'center' }}><h2>{t.start || t.name}</h2>{t.startText && <p>{t.startText}</p>}</div>
      {takes && <FilePick accept={f.needs_mesh ? ACCEPT.mesh : ACCEPT.image} onFile={(x) => s.upload(x)} className="btn copper">{f.needs_mesh ? 'Choose 3D model' : 'Choose picture'}</FilePick>}
      {f.id === 'relief' && s.values.mode === 'clay' && <><Examples /><button type="button" className="link" onClick={onPrompts}>Only have a photo? Turn it into a clay picture</button></>}
    </div>
  )
}

const plainError = (m: string) =>
  /not reachable|ECONNREFUSED/i.test(m) ? 'The image engine is still starting. Wait a minute, then try again.'
    : /out of memory|CUDA.*alloc/i.test(m) ? 'The graphics card is out of memory. Try a smaller picture or less detail.'
    : /busy|409/i.test(m) ? 'The GPU PC is working on something else. Try again when it is done.'
    : /failed to fetch|networkerror|load failed/i.test(m) ? 'The connection to the GPU PC was lost.' : ''

// ---- files ----
// [artifact, file ending, name, for which programs]. The server makes .tif and .bmp from the stored PNG.
type FileRow = [string, string, string, string, string]
const MACHINE: FileRow[] = [
  ['heightmap', '', 'PNG 16-bit', 'Most programs', 'Height map for LightBurn and most other programs'],
  ['heightmap', '.tif', 'TIFF 16-bit', 'Aspire, ArtCAM', 'Height map for Aspire, ArtCAM and Carveco'],
  ['heightmap', '.bmp', 'BMP 8-bit', 'JDPaint, Mach3', 'Height map for JDPaint, Mach3 and EZCAD'],
  ['stl', '', 'STL', 'VCarve, Fusion', '3D model for VCarve, Fusion, other CAM programs and 3D printing'],
  ['shaded', '', 'Picture', 'For customers', 'Picture of the relief to show a customer']]
const withEnding = (url: string, end: string) => (end ? url.replace(/\.png(?=\?|$)/, end) : url)

function Files({ s, rec, view }: { s: Studio; rec: RunRecord; view?: View }) {
  const machine = MACHINE.filter(([k]) => rec.artifacts[k]), relief = !!rec.artifacts.heightmap
  const list = relief ? machine : Object.entries(rec.artifacts).map(([k, url]) => [k, '', artName(k), extOf(url), `Download ${artName(k)}`] as FileRow)
  const wait = s.filesOld && rec.feature === 'relief'
  // the picture for another tool: the one on screen, or for a 3D view the shaded picture
  const shown = view && view.id !== 'before' && (view.kind === 'image' || view.kind === 'compare') ? view.url : rec.artifacts.shaded || rec.artifacts.image || rec.artifacts.heightmap || Object.values(rec.artifacts).find((u) => kindOf(u) === 'image')
  const pic = shown && kindOf(shown) === 'image' && extOf(shown) !== 'SVG' ? shown : ''
  const first = toolOf({ id: homeOf(rec.feature), name: rec.name }).next || []
  const others = s.features.filter((x) => x.needs_image && x.id !== homeOf(rec.feature)).map((x) => x.id)
  const tools = [...first.filter((x) => others.includes(x)), ...others.filter((x) => !first.includes(x))]
  return (
    <div className={`files ${wait ? 'wait' : ''}`}>
      {list.map(([k, end, name, use, title]) => (
        <a key={k + end} className="file" href={withEnding(rec.artifacts[k], end)} download title={title}><Icon name="download" size={16} /><span><b>{name}</b><small>{use}</small></span></a>
      ))}
      {wait && <span className="hflex mut"><span className="spin" />Updating files…</span>}
      {pic && <div style={{ marginLeft: 'auto', display: 'flex', flexShrink: 0 }}><Popover side="up" button={(p) => <button type="button" className="file" {...p}><Icon name="arrow" size={16} /><span><b>Use in…</b><small>another tool</small></span></button>}>
        {(close) => <div style={{ maxHeight: 330, overflowY: 'auto' }}>{tools.map((id) => <button key={id} type="button" className="item" onClick={() => { close(); s.sendTo(id, pic) }}><Icon name={iconOf(s.features.find((x) => x.id === id)!)} size={15} />{toolName(id, id)}</button>)}</div>}
      </Popover></div>}
    </div>
  )
}

// ---- recent results ----
function Shot({ s, h, big, onOpen }: { s: Studio; h: RunRecord; big?: boolean; onOpen?: () => void }) {
  const name = toolName(h.feature, h.name), when = relativeTime(h.created_at)
  return (
    <button type="button" className="shot" aria-current={s.record?.job === h.job} title={`${name}, ${when}`} aria-label={`Open ${name}, ${when}`} onClick={() => { s.openJob(h); onOpen?.() }}>
      {h.thumb ? <img loading="lazy" src={small(h.thumb, big ? 320 : 160)} alt="" /> : <Icon name={iconOf({ id: h.feature, icon: h.icon })} size={18} sw={1.6} />}
    </button>
  )
}
function Recent({ s }: { s: Studio }) {
  const [all, setAll] = useState(false)
  const mine = s.jobs.filter((h) => homeOf(h.feature) === s.activeId)
  if (!s.jobs.length) return null
  return (
    <div className="film">
      <span className="mut">Recent</span>
      <div className="film-row">{mine.length ? mine.map((h) => <Shot key={h.job} s={s} h={h} />) : <span className="mut">Nothing from this tool yet.</span>}</div>
      <button type="button" className="link" onClick={() => setAll(true)}>All results</button>
      {all && <Modal title="All results" onClose={() => setAll(false)}><div className="shelf">{s.jobs.map((h) => <figure key={h.job}><Shot s={s} h={h} big onOpen={() => setAll(false)} /><figcaption><b className="cut">{toolName(h.feature, h.name)}</b><span className="hint">{relativeTime(h.created_at)}</span></figcaption></figure>)}</div></Modal>}
    </div>
  )
}

function Elsewhere({ s, job }: { s: Studio; job: LiveJob }) {
  return (
    <div className="note" role="status"><span className="live" />
      <span className="grow"><b>{toolName(job.feature, job.name)}</b> is running on the GPU PC ({fmtDur(job.elapsed_s)}, started {job.from === 'the box' ? 'there' : `from ${job.from}`}). You can start yours when it is done.</span>
      <Button size="sm" onClick={s.watch}>Watch</Button></div>
  )
}

export default function Stage({ s, onMenu, onPrompts }: { s: Studio; onMenu: () => void; onPrompts: () => void }) {
  const f = s.active!, t = toolOf(f), rec = s.record
  const [viewId, setViewId] = useState('')
  const [tips, setTips] = useState(false)
  const win = useRef<HTMLDivElement>(null)
  const before = f.needs_image ? s.input?.url || rec?.input || '' : ''
  const views = rec ? viewsOf(rec, f, before) : []
  const view = views.find((x) => x.id === viewId) || views[0]
  useEffect(() => { setViewId('') }, [f.id, rec?.job])       // a new result opens on its best view

  const engine = engineState(f, s.comfy, s.values)
  const running = s.runningHere || s.watchHere
  const setup = !running && !rec && engine === 'setup' && !s.offline
  const full = () => (document.fullscreenElement ? document.exitFullscreen() : win.current!.requestFullscreen()).catch(() => {})
  const fullBtn = <button type="button" className="win-btn" title="Full screen" aria-label="Full screen" onClick={full}><Icon name="expand" size={14} /></button>

  // the real proportions of the plate for the 3D view
  const widthPx = Number(rec?.meta?.input_width) || Number(/(\d+)/.exec(rec?.meta?.dimensions || '')?.[1]) || 0
  const val = (k: string, d: number) => Number((s.values[k] ?? rec?.meta?.params?.[k])) || d
  const widthMm = widthPx * val('pixel_mm', 0.1), depth = widthMm ? Math.min(0.5, val('relief_depth_mm', 5) / widthMm) : 0.06
  const lite = f.id === 'relief' && s.models && !s.models.installed && !(rec?.meta?.notice && !s.models.busy)      // the result says it itself

  const wait3d = <div className="center"><p>Loading the 3D view…</p></div>
  const poster = rec?.artifacts.shaded && small(rec.artifacts.shaded, 900)

  const body = () => {
    if (s.runningHere) return <RunView p={s.progress} elapsed={s.elapsed} f={f} onStop={s.cancel} />
    if (s.watchHere && s.liveJob) return <RunView p={s.live} elapsed={s.liveJob.elapsed_s} f={f} onStop={s.watchStop} who={`Started ${s.liveJob.from === 'the box' ? 'on the GPU PC' : `from ${s.liveJob.from}`}`} />
    if (setup) return <Setup s={s} />
    if (s.error) return (
      <div className="center" role="alert"><Icon name="warning" size={34} sw={1.5} /><h2>That did not work</h2><p>{plainError(s.error) || s.error}</p>
        {plainError(s.error) && <p style={{ fontSize: 12, overflowWrap: 'anywhere' }}>{s.error.slice(0, 240)}</p>}
        <div className="hflex"><Button kind="copper" onClick={s.generate} disabled={s.running || s.watching || s.offline}>Try again</Button><Button onClick={s.dismissError}>Back</Button></div></div>
    )
    if (!rec || !view) return <Start s={s} f={f} onPrompts={onPrompts} />
    if (view.kind === 'relief') return <Suspense fallback={poster ? <Poster src={poster} /> : wait3d}><ReliefViewer key={rec.job} url={view.url} depthRatio={depth} busy={s.tuning} poster={poster}>{fullBtn}</ReliefViewer></Suspense>
    if (view.kind === 'glb') return <Suspense fallback={wait3d}><ModelViewer url={view.url}>{fullBtn}</ModelViewer></Suspense>
    if (view.kind === 'audio') return <div className="center"><Icon name="waveform" size={40} sw={1.4} /><audio src={view.url} controls style={{ width: 'min(440px,100%)' }} /><p style={{ whiteSpace: 'pre-wrap' }}>{String(rec.meta?.params?.text || '').slice(0, 400)}</p></div>
    if (view.kind === 'compare') return <><Compare before={small(before, 1600)} after={small(view.url, 1600)} /><div className="win-foot"><span /><div className="hflex">{fullBtn}</div></div></>
    const svg = extOf(view.url) === 'SVG', clear = view.id === 'cutout' && effective(f, s.values, 'background') === 'transparent'
    return <><div className={`picture ${svg ? 'paper wide' : clear ? 'clear' : ''}`}><img src={small(view.url, 1600)} alt={view.label} /></div>
      {s.tuning && <span className="win-tag"><span className="spin" />Updating…</span>}<div className="win-foot"><span /><div className="hflex">{fullBtn}</div></div></>
  }
  const showResult = !!rec && !running && !s.error && !setup
  const m = rec?.meta
  return (
    <main className="stage">
      <header className="stage-bar">
        <span className="menu-btn"><IconButton icon="menu" label="Open the menu" onClick={onMenu} /></span>
        <h1>{t.name}</h1><span className="blurb mut cut grow">{t.blurb}</span>
        {showResult && views.length > 1 && (views.length > 5
          ? <div style={{ width: 170 }}><Select label="View" options={views.map((x) => ({ value: x.id, label: x.label }))} value={view.id} onChange={setViewId} /></div>
          : <Segmented label="View" options={views.map((x) => ({ value: x.id, label: x.label }))} value={view.id} onChange={setViewId} />)}
        {showResult && m && <Popover button={(p) => <IconButton icon="info" label="About this result" {...p} />}>{() => (
          <dl style={{ width: 250 }}>
            {widthMm > 0 && rec!.artifacts.heightmap && !f.needs_mesh && <><dt>Real width</dt><dd className="num">{parseFloat(widthMm.toFixed(1))} mm</dd></>}
            <dt>Picture size</dt><dd className="num">{m.dimensions || 'none'}</dd><dt>All files</dt><dd className="num">{m.file_size || 'none'}</dd>
            <dt>Time taken</dt><dd className="num">{fmtDur(m.duration_s)}</dd><dt>Model</dt><dd>{m.model || 'none'}</dd>{m.seed != null && <><dt>Seed</dt><dd className="num">{m.seed}</dd></>}
          </dl>)}</Popover>}
        {!!f.guide?.length && <IconButton icon="help" label="How it works and tips" onClick={() => setTips(true)} />}
      </header>
      {s.offline && <div className="note bad" role="alert"><Icon name="warning" size={17} /><span className="grow"><b>The GPU PC is not answering.</b> It may be asleep: move its mouse. If that does not help, run start.bat there. This page connects again by itself.</span></div>}
      {!s.offline && s.watching && !s.watchHere && s.liveJob && <Elsewhere s={s} job={s.liveJob} />}
      {lite && <div className="note warn"><Icon name="warning" size={17} /><span className="grow">{s.models!.busy ? <><b>Downloading the relief models.</b> <span className="mut">{s.models!.log?.[s.models!.log.length - 1]}</span></> : <><b>Rough preview only.</b> The relief models are not on this PC, so results have little detail.</>}</span>
        {!s.models!.busy && <Button size="sm" onClick={s.downloadWeights}>Download (0.5 GB)</Button>}</div>}
      <div className="window" ref={win}>{body()}</div>
      {showResult && m?.notice && <div className="note warn"><Icon name="warning" size={17} /><span>{m.notice}</span></div>}
      {showResult && <Files s={s} rec={rec!} view={view} />}
      <Recent s={s} />
      {tips && <Modal title={`${t.name}: how it works`} onClose={() => setTips(false)}>{f.guide!.map((g) => <section key={g.h}><h3>{g.h}</h3><p style={{ color: 'var(--ink-2)', whiteSpace: 'pre-line' }}>{g.b}</p></section>)}</Modal>}
    </main>
  )
}
