// useStudio: all app state, wired to the real endpoints. Each tool keeps its own picture,
// settings and last result, so changing tools loses nothing. One run at a time (one GPU).
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  FeatureSchema, RunRecord, Progress, SystemInfo, ModelsStatus, ComfyStatus,
  getFeatures, getProgress, getSystem, getJobs, getModelsStatus, modelsDownload, cancelRun,
  getComfyStatus, comfyInstall, comfyDownload, comfyStart, comfyRestart, comfyInterrupt,
  runFeature, fmtDur, retuneRelief, BusyError,
} from './api'
import { homeOf, settingsFrom, toolName, toolOf } from './tools'

export type RunState = 'idle' | 'submitting' | 'running'
export type Toast = { id: number; tone: 'success' | 'info' | 'danger'; msg: string; action?: { label: string; run: () => void } }
export type Upload = { file: File | null; url: string; name: string }   // url without a file: a picture that is still on the box

const defaultsFor = (f: FeatureSchema) => Object.fromEntries(f.params.map((p) => [p.name, p.default])) as Record<string, any>
const fromHash = () => decodeURIComponent(window.location.hash.slice(1))
const free = (u?: Upload | null) => { if (u?.file && u.url) URL.revokeObjectURL(u.url) }

// Settings that change a finished relief in place, and the ones that only change its files.
export const LIVE = ['clay_detail', 'deepen', 'clay_smooth', 'clay_curve',
  'flat_areas', 'groove', 'clay_base', 'low_relief', 'photo_detail',
  'ft_brightness', 'ft_contrast', 'ft_intensity', 'ft_highlights', 'ft_shadows', 'ft_midtones', 'carve_side']
export const LIVE_FILES = [...LIVE, 'relief_depth_mm', 'pixel_mm', 'out_size', 'stl_full', 'make_solid']
const keyOf = (v: Record<string, any>, keys: string[]) => JSON.stringify(keys.map((k) => v?.[k]))
/** Can the sliders change this result? Not when it was made by a model that is no longer in the program. */
export const isLive = (rec?: RunRecord | null) => {
  const p = rec?.meta?.params
  return rec?.feature === 'relief' && (p?.mode === 'photo_relief' || (p?.mode === 'clay' && (p.clay_model ?? ('clay_mix' in p ? 'v2l' : 'relief')) === 'relief'))
}

export function useStudio() {
  const [features, setFeatures] = useState<FeatureSchema[]>([])
  const [activeId, setActiveId] = useState('')
  const [values, setValues] = useState<Record<string, Record<string, any>>>({})
  const [inputs, setInputs] = useState<Record<string, Upload | null>>({})
  const [inputs2, setInputs2] = useState<Record<string, Upload | null>>({})     // second picture (Room mockup, Try a material)
  const [records, setRecords] = useState<Record<string, RunRecord | null>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [systemOpen, setSystemOpen] = useState(false)

  const [runState, setRunState] = useState<RunState>('idle')
  const [runId, setRunId] = useState('')                       // the tool that runs
  const [progress, setProgress] = useState<Progress | null>(null)
  const [elapsed, setElapsed] = useState(0)
  const [live, setLive] = useState<Progress | null>(null)      // what the box runs now, polled while idle
  const [watchId, setWatchId] = useState('')                   // job of another browser opened with "Watch"

  const [comfy, setComfy] = useState<ComfyStatus | null>(null)
  const [models, setModels] = useState<ModelsStatus | null>(null)
  const [system, setSystem] = useState<SystemInfo | null>(null)
  const [offline, setOffline] = useState(false)
  const [jobs, setJobs] = useState<RunRecord[]>([])
  const [toasts, setToasts] = useState<Toast[]>([])

  const latest = useRef({ values, inputs, inputs2, records, activeId, features })
  latest.current = { values, inputs, inputs2, records, activeId, features }
  const abort = useRef<AbortController | null>(null)
  const t0 = useRef(0)
  const token = useRef(0)              // makes the answer of a cancelled run worthless
  const myRun = useRef('')             // sent with our run, so the live view can tell it is ours
  const toastId = useRef(0)

  const dropToast = useCallback((id: number) => setToasts((t) => t.filter((x) => x.id !== id)), [])
  const addToast = useCallback((tone: Toast['tone'], msg: string, action?: Toast['action']) => {
    const id = ++toastId.current
    setToasts((t) => [...t.slice(-2), { id, tone, msg, action }])
    setTimeout(() => dropToast(id), action ? 9000 : 4600)
  }, [dropToast])

  // ---- start and background status ----
  const refreshJobs = useCallback(() => getJobs().then((j) => { setJobs(j); return j }).catch(() => [] as RunRecord[]), [])
  const refreshComfy = useCallback(() => { getComfyStatus().then(setComfy).catch(() => {}) }, [])
  const refreshSystem = useCallback(() => getSystem().then(setSystem), [])
  const loadFeatures = useCallback(() => getFeatures().then((fs) => {
    setFeatures(fs)
    setValues((v) => (Object.keys(v).length ? v : Object.fromEntries(fs.map((f) => [f.id, defaultsFor(f)]))))
    setActiveId((a) => {
      const h = a || fromHash()
      return h === 'chat' || fs.some((f) => f.id === h) ? h : fs[0]?.id || ''
    })
  }), [])

  useEffect(() => {
    let fails = 0, alive = true
    let waiting = false                    // on a slow link, do not send the next round before the last one is back
    const tick = () => {
      if (waiting) return
      waiting = true
      getModelsStatus().then((m) => alive && setModels(m)); refreshComfy()
      refreshSystem().then(() => {
        if (!alive) return
        if (fails > 1 || !latest.current.features.length) { loadFeatures().catch(() => {}); refreshJobs() }     // first load, or the box came back
        fails = 0; setOffline(false)
      }).catch(() => { if (++fails > 1 && alive) setOffline(true) }).finally(() => { waiting = false })
    }
    tick()
    const t = setInterval(tick, 2800)
    return () => { alive = false; clearInterval(t) }
  }, [loadFeatures, refreshComfy, refreshJobs, refreshSystem])

  // the tool is in the address, so reload and the Back button work
  useEffect(() => { if (activeId && fromHash() !== activeId) window.history.pushState(null, '', `#${activeId}`) }, [activeId])
  useEffect(() => {
    const go = () => { const h = fromHash(); if (h === 'chat' || latest.current.features.some((f) => f.id === h)) setActiveId(h) }
    window.addEventListener('popstate', go)
    return () => window.removeEventListener('popstate', go)
  }, [])

  const active = features.find((f) => f.id === activeId) || null
  const record = records[activeId] || null
  const error = errors[activeId] || ''
  const running = runState !== 'idle'
  const runningHere = running && runId === activeId

  // ---- the box's current job, when another browser started it ----
  const liveJob = live?.job || null
  const watching = !running && !!liveJob && liveJob.client_run !== myRun.current
  const watchHere = watching && liveJob?.feature === activeId && (watchId === liveJob.id || (!record && !error && !inputs[activeId]))
  const wasHere = useRef(false)
  const watched = useRef<NonNullable<Progress['job']> | null>(null)

  useEffect(() => {
    if (running) return
    let alive = true
    let waiting = false
    const tick = () => {
      if (waiting) return
      waiting = true
      getProgress().then((p) => { if (alive) setLive(p) }).catch(() => {}).finally(() => { waiting = false })
    }
    tick()
    const t = setInterval(tick, 1000)
    return () => { alive = false; clearInterval(t) }
  }, [running])

  const openJob = useCallback((rec: RunRecord) => {
    const f = homeOf(rec.feature), tool = latest.current.features.find((x) => x.id === f), old = rec.meta?.params
    setErrors((s) => ({ ...s, [f]: '' }))
    if (old && tool && (f === rec.feature || rec.feature === 'clarity')) {
      const set = settingsFrom(tool, rec.feature === 'clarity' ? { ...old, mode: 'detail' } : old)
      setValues((s) => ({ ...s, [f]: { ...s[f], ...set } }))
    }
    const back = (url?: string | null): Upload | null => (url ? { file: null, url, name: decodeURIComponent(url.split('/').pop() || '').replace(/^input2?_/, '') } : null)
    setInputs((s) => { free(s[f]); return { ...s, [f]: back(rec.input) } })          // the picture this job was made from
    setInputs2((s) => { free(s[f]); return { ...s, [f]: back(rec.input2) } })
    setRecords((s) => ({ ...s, [f]: rec }))
    setActiveId(f); setWatchId('')
  }, [])

  // a watched job ended: open it if its tool was showing it, otherwise offer it
  useEffect(() => {
    const prev = watched.current, here = wasHere.current
    watched.current = watching ? liveJob : null
    wasHere.current = watchHere
    if (!prev || (watching && liveJob?.id === prev.id)) return
    refreshJobs().then((js) => {
      const rec = js.find((r) => r.job === prev.id), name = toolName(prev.feature, prev.name)
      if (!rec) { addToast('info', `${name} stopped before it was finished.`); return }
      if (here) openJob({ ...rec, input: rec.input ?? prev.input })
      else addToast('success', `${toolOf({ id: rec.feature, name: rec.name }).done}.`, { label: 'Open', run: () => openJob(rec) })
    })
  }, [watching, watchHere, liveJob?.id, refreshJobs, addToast, openJob])

  const watch = useCallback(() => { if (liveJob) { setWatchId(liveJob.id); setActiveId(liveJob.feature) } }, [liveJob])
  const watchStop = useCallback(() => {
    if (!liveJob) return
    const name = toolName(liveJob.feature, liveJob.name)
    if (!window.confirm(`Stop “${name}”? It was started ${liveJob.from === 'the box' ? 'on the GPU PC' : `from ${liveJob.from}`}.`)) return
    cancelRun().catch(() => {}); comfyInterrupt().catch(() => {})
    addToast('info', `Stopping ${name}…`)
  }, [liveJob, addToast])

  // ---- run ----
  useEffect(() => {
    if (!running) return
    let alive = true
    const tick = () => getProgress().then((p) => {
      if (!alive) return
      setProgress(p)
      if (p.active) setRunState((s) => (s === 'submitting' ? 'running' : s))
    }).catch(() => {})
    tick()
    const tp = setInterval(tick, 400)
    const te = setInterval(() => setElapsed((performance.now() - t0.current) / 1000), 200)
    return () => { alive = false; clearInterval(tp); clearInterval(te) }
  }, [running])

  const asFile = async (u: Upload | null | undefined): Promise<File | null> => {
    if (!u) return null
    if (u.file) return u.file
    const r = await fetch(u.url)
    if (!r.ok) throw new Error('The original picture is no longer on the GPU PC. Choose it again.')
    const b = await r.blob()
    return new File([b], u.name, { type: b.type })
  }

  const generate = useCallback(async () => {
    const now = latest.current, id = now.activeId, f = now.features.find((x) => x.id === id)
    if (!f || running) return
    const mine = ++token.current, keep = now.records[id] || null
    myRun.current = Math.random().toString(36).slice(2) + Date.now().toString(36)
    t0.current = performance.now()
    setErrors((s) => ({ ...s, [id]: '' })); setProgress(null); setElapsed(0); setRunId(id); setRunState('submitting')
    setRecords((s) => ({ ...s, [id]: null }))
    setTimeout(() => { if (token.current === mine) setRunState((s) => (s === 'submitting' ? 'running' : s)) }, 700)   // fast jobs never report progress
    const ac = new AbortController(); abort.current = ac
    kept.current = { id, rec: keep }
    const t = toolOf(f)
    try {
      const rec = await runFeature(id, await asFile(now.inputs[id]), now.values[id] || {}, ac.signal, await asFile(now.inputs2[id]), myRun.current)
      if (token.current !== mine) return
      setRecords((s) => ({ ...s, [id]: rec })); setRunState('idle')
      const elsewhere = latest.current.activeId !== id
      addToast('success', `${t.done} in ${fmtDur(rec.meta.duration_s)}`, elsewhere ? { label: 'Open', run: () => setActiveId(id) } : undefined)
    } catch (e: any) {
      if (token.current !== mine) return
      setErrors((s) => ({ ...s, [id]: e.message || String(e) })); setRecords((s) => ({ ...s, [id]: keep })); setRunState('idle')
      if (latest.current.activeId !== id) addToast('danger', `${t.name} did not work.`, { label: 'Open', run: () => setActiveId(id) })
    }
    refreshJobs(); refreshSystem().catch(() => {})
  }, [running, addToast, refreshJobs, refreshSystem])
  const kept = useRef<{ id: string; rec: RunRecord | null }>({ id: '', rec: null })

  const cancel = useCallback(() => {
    token.current++
    abort.current?.abort()
    comfyInterrupt().catch(() => {}); cancelRun().catch(() => {})
    const { id, rec } = kept.current
    setRecords((s) => ({ ...s, [id]: rec }))                    // the result from before is back
    setRunState('idle'); setProgress(null)
  }, [])

  // ---- choices ----
  const select = useCallback((id: string) => { setActiveId(id); setWatchId('') }, [])
  const setVal = useCallback((name: string, v: any) => {
    const id = latest.current.activeId
    setValues((s) => ({ ...s, [id]: { ...s[id], [name]: v } }))
  }, [])
  const putFile = useCallback((id: string, file: File, second = false) => {
    const u: Upload = { file, url: URL.createObjectURL(file), name: file.name };
    (second ? setInputs2 : setInputs)((s) => { free(s[id]); return { ...s, [id]: u } })
    setRecords((s) => ({ ...s, [id]: null })); setErrors((s) => ({ ...s, [id]: '' }))      // the old result stays in Recent
  }, [])
  const upload = useCallback((file: File, second = false) => putFile(latest.current.activeId, file, second), [putFile])
  const dismissError = useCallback(() => setErrors((s) => ({ ...s, [latest.current.activeId]: '' })), [])

  /** Take a result picture into another tool. */
  const sendTo = useCallback(async (id: string, url: string) => {
    try {
      const f = await asFile({ file: null, url, name: decodeURIComponent(url.split('?')[0].split('/').pop() || 'picture.png') })
      if (f) { putFile(id, f, !!toolOf({ id, name: '' }).second); setActiveId(id) }
    } catch { addToast('danger', 'Could not load that picture from the GPU PC.') }
  }, [putFile, addToast])

  const downloadWeights = useCallback(() => {
    modelsDownload().then(() => addToast('info', 'Downloading the relief models…')).catch((e) => addToast('danger', `Download did not start: ${e.message}`))
  }, [addToast])
  const doComfy = useCallback((which: 'install' | 'download' | 'start' | 'restart') => {
    const fn = { install: comfyInstall, download: comfyDownload, restart: comfyRestart, start: comfyStart }[which]
    fn().then(refreshComfy).catch((e) => addToast('danger', `That did not work: ${e.message}`))
  }, [refreshComfy, addToast])

  // ---- live tuning of a finished relief ----
  // A change in LIVE redraws the 3D view at once (~0.3 s); 0.9 s after the last change the
  // files are rebuilt, so downloads always match the sliders.
  const [tuning, setTuning] = useState(false)
  const [filesOld, setFilesOld] = useState(false)
  const tune = useRef({ job: '', live: '', final: '', busy: false, pendLive: false, pendFinal: false, tLive: 0 as any, tFinal: 0 as any })

  const sendTune = useCallback(async (final: boolean) => {
    const t = tune.current
    if (t.busy) { if (final) t.pendFinal = true; else t.pendLive = true; return }
    const job = t.job, v = { ...(latest.current.values.relief || {}) }
    if (!job || keyOf(v, final ? LIVE_FILES : LIVE) === (final ? t.final : t.live)) return
    t.busy = true; setTuning(true)
    let retry = false
    const patch = (fn: (r: RunRecord) => RunRecord) => setRecords((s) => (s.relief?.job === job ? { ...s, relief: fn(s.relief) } : s))
    try {
      const r = await retuneRelief(job, v, final)
      if (tune.current.job !== job) return
      t.live = keyOf(v, LIVE)
      if (final) {
        t.final = keyOf(v, LIVE_FILES)
        patch((rec) => ({ ...rec, ...r, input: rec.input } as RunRecord))
        refreshJobs()
      } else patch((rec) => ({ ...rec, artifacts: { ...rec.artifacts, ...r.artifacts } }))
    } catch (e: any) {
      if (e instanceof BusyError) retry = true
      else { addToast('danger', `The change could not be applied: ${e.message || e}`); if (final) setFilesOld(false) }
    } finally {
      t.busy = false
      if (retry) { if (final) t.pendFinal = true; else t.pendLive = true; setTimeout(() => sendTune(final), 1000) }
      else if (t.pendLive) { t.pendLive = false; sendTune(false) }
      else if (t.pendFinal) { t.pendFinal = false; sendTune(true) }
      if (!t.busy) setTuning(false)
    }
  }, [addToast, refreshJobs])

  const relief = records.relief
  useEffect(() => {
    const t = tune.current, v = values.relief
    if (!relief || !isLive(relief)) { t.job = ''; setFilesOld(false); return }
    if (t.job !== relief.job) {                 // a new result: its own settings are the starting point
      const base = { ...v, ...relief.meta.params }
      t.job = relief.job; t.live = keyOf(base, LIVE); t.final = keyOf(base, LIVE_FILES)
      t.pendLive = t.pendFinal = false
    }
    const late = keyOf(v, LIVE_FILES) !== t.final
    setFilesOld(late)
    if (keyOf(v, LIVE) !== t.live) { clearTimeout(t.tLive); t.tLive = setTimeout(() => sendTune(false), 120) }
    if (late) { clearTimeout(t.tFinal); t.tFinal = setTimeout(() => sendTune(true), 900) }
  }, [values.relief, relief, sendTune])

  return {
    features, active, activeId, values: values[activeId] || {}, input: inputs[activeId] || null, input2: inputs2[activeId] || null,
    record, error, runState, runId, running, runningHere, progress, elapsed, live, liveJob, watching, watchHere, watch, watchStop,
    tuning, filesOld, comfy, models, system, offline, jobs, toasts, systemOpen, setSystemOpen,
    select, setVal, upload, generate, cancel, dismissError, sendTo, openJob, downloadWeights, doComfy, addToast, dropToast,
  }
}

export type Studio = ReturnType<typeof useStudio>
