// useStudio — all app state wired to real endpoints: feature schemas, per-feature param
// values + image, the run state machine (submit → live progress → result/error), and
// background polling for comfy/models/system/jobs. No simulated data.
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  FeatureSchema, RunRecord, Progress, SystemInfo, ModelsStatus, ComfyStatus,
  getFeatures, getProgress, getSystem, getJobs, getModelsStatus, modelsDownload, cancelRun,
  getComfyStatus, comfyInstall, comfyDownload, comfyStart, comfyRestart, comfyInterrupt,
  comfyInstallKrea2Edit,
  runFeature, fmtDur, retuneRelief, BusyError,
} from './api'

export type RunState = 'idle' | 'submitting' | 'running' | 'result' | 'error'
export type Toast = { id: number; tone: string; msg: string }

function defaultsFor(f: FeatureSchema): Record<string, any> {
  const o: Record<string, any> = {}
  for (const p of f.params) o[p.name] = p.default
  return o
}

export function useStudio() {
  const [features, setFeatures] = useState<FeatureSchema[]>([])
  const [activeId, setActiveId] = useState('')
  const [values, setValues] = useState<Record<string, Record<string, any>>>({})
  const [files, setFiles] = useState<Record<string, File | null>>({})
  const [previews, setPreviews] = useState<Record<string, string>>({})
  const [files2, setFiles2] = useState<Record<string, File | null>>({})   // optional 2nd image (e.g. Room Mockup design)
  const [previews2, setPreviews2] = useState<Record<string, string>>({})
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [filesOld, setFilesOld] = useState(false)      // a slider change is not in the download files yet
  const [sysOpen, setSysOpen] = useState(false)

  const [runState, setRunState] = useState<RunState>('idle')
  const [record, setRecord] = useState<RunRecord | null>(null)
  const [error, setError] = useState('')
  const [progress, setProgress] = useState<Progress | null>(null)
  const [elapsed, setElapsed] = useState(0)
  const [live, setLive] = useState<Progress | null>(null)   // what the box runs now, polled while idle

  const [comfy, setComfy] = useState<ComfyStatus | null>(null)
  const [models, setModels] = useState<ModelsStatus | null>(null)
  const [system, setSystem] = useState<SystemInfo | null>(null)
  const [jobs, setJobs] = useState<RunRecord[]>([])
  const [toasts, setToasts] = useState<Toast[]>([])
  const [bootErr, setBootErr] = useState('')

  const tid = useRef(0)
  const abortRef = useRef<AbortController | null>(null)
  const t0 = useRef(0)
  const runId = useRef(0)   // invalidates a superseded/cancelled in-flight run
  const myRun = useRef('')  // token sent with our run, so the live view can tell it's ours

  const addToast = useCallback((tone: string, msg: string) => {
    const id = ++tid.current
    setToasts((t) => [...t, { id, tone, msg }])
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 4600)
  }, [])

  // ---- bootstrap: feature schemas ----
  useEffect(() => {
    getFeatures().then((fs) => {
      setFeatures(fs)
      setActiveId((a) => a || fs[0]?.id || '')
      const v: Record<string, Record<string, any>> = {}
      fs.forEach((f) => { v[f.id] = defaultsFor(f) })
      setValues(v)
    }).catch((e) => setBootErr(e.message))
    refreshJobs()
  }, [])

  const active = features.find((f) => f.id === activeId) || null

  // ---- background polling ----
  const refreshComfy = useCallback(() => { getComfyStatus().then(setComfy).catch(() => {}) }, [])
  const refreshModels = useCallback(() => { getModelsStatus().then(setModels).catch(() => {}) }, [])
  const refreshSystem = useCallback(() => { getSystem().then(setSystem).catch(() => {}) }, [])
  const refreshJobs = useCallback(() => { getJobs().then(setJobs).catch(() => {}) }, [])

  // one cheap poll loop for engine/models/system (stable deps → no interval churn)
  useEffect(() => {
    const tick = () => { refreshComfy(); refreshModels(); refreshSystem() }
    tick()
    const t = setInterval(tick, 2800)
    return () => clearInterval(t)
  }, [refreshComfy, refreshModels, refreshSystem])

  // ---- run flow ----
  const running = runState === 'submitting' || runState === 'running'

  // ---- live view: the job the box is running for another browser ----
  const liveJob = live?.job || null
  const watching = !running && !!liveJob && liveJob.client_run !== myRun.current
  const view = useRef({ runState, record })
  view.current = { runState, record }
  const watchedJob = useRef<NonNullable<Progress['job']> | null>(null)

  useEffect(() => {
    if (running) return
    let alive = true
    const tick = () => getProgress().then((p) => { if (alive) setLive(p) }).catch(() => {})
    tick()
    const t = setInterval(tick, 1000)
    return () => { alive = false; clearInterval(t) }
  }, [running])

  // when a watched job ends: open its result if nothing of ours is on screen, else say so
  useEffect(() => {
    const prev = watchedJob.current
    watchedJob.current = watching ? liveJob : null
    if (!prev || (watching && liveJob?.id === prev.id)) return
    getJobs().then((js) => {
      setJobs(js); refreshSystem()
      const rec = js.find((r) => r.job === prev.id)
      if (!rec) { addToast('info', `${prev.name} stopped on the box (failed or cancelled).`); return }
      if (view.current.runState === 'idle' && !view.current.record) {
        // its settings, not ours: otherwise the live re-tune below rebuilds its files with our sliders
        setValues((s) => ({ ...s, [rec.feature]: { ...s[rec.feature], ...rec.meta.params } }))
        setActiveId(rec.feature); setRecord({ ...rec, input: prev.input }); setRunState('result')
        addToast('success', `${prev.name} finished on the box · ${fmtDur(rec.meta.duration_s)}`)
      } else {
        addToast('success', `${prev.name} finished on the box. It's in History.`)
      }
    }).catch(() => {})
  }, [watching, liveJob?.id])

  const watch = useCallback(() => { setRecord(null); setError(''); setRunState('idle') }, [])
  const watchCancel = useCallback(() => {
    if (!liveJob) return
    const who = liveJob.from === 'the box' ? 'at the box' : `from ${liveJob.from}`
    if (!window.confirm(`Stop ${liveJob.name}? It was started ${who}.`)) return
    cancelRun().catch(() => {}); comfyInterrupt().catch(() => {})
    addToast('info', `Stopping ${liveJob.name}…`)
  }, [liveJob, addToast])

  useEffect(() => {
    if (!running) return
    let alive = true
    const tick = async () => {
      try {
        const p = await getProgress()
        if (!alive) return
        setProgress(p)
        if (p.active) setRunState((s) => (s === 'submitting' ? 'running' : s))
      } catch { /* ignore */ }
    }
    tick()
    const tp = setInterval(tick, 400)
    const te = setInterval(() => setElapsed((performance.now() - t0.current) / 1000), 100)
    return () => { alive = false; clearInterval(tp); clearInterval(te) }
  }, [running])

  const generate = useCallback(async () => {
    const f = active
    if (!f || running) return
    if (f.needs_image && !files[f.id]) return
    if (f.needs_image2 && !files2[f.id]) return
    const myId = ++runId.current
    myRun.current = Math.random().toString(36).slice(2) + Date.now().toString(36)
    t0.current = performance.now()
    setError(''); setRecord(null); setProgress(null); setElapsed(0); setRunState('submitting')
    // fallback so fast jobs (no progress.active tick) still flip to 'running'
    setTimeout(() => { if (runId.current === myId) setRunState((s) => (s === 'submitting' ? 'running' : s)) }, 700)
    const ac = new AbortController(); abortRef.current = ac
    try {
      const rec = await runFeature(f.id, files[f.id] || null, values[f.id] || {}, ac.signal, files2[f.id] || null, myRun.current)
      if (runId.current !== myId) return        // cancelled/superseded → drop this result
      setRecord(rec); setRunState('result')
      addToast('success', `${f.name} complete · ${fmtDur(rec.meta.duration_s)}`)
      refreshJobs(); refreshSystem()
    } catch (e: any) {
      if (runId.current !== myId) return         // cancelled → ignore (cancel already reset)
      setError(e.message || String(e)); setRunState('error'); addToast('danger', `${f.name} failed`)
    }
  }, [active, running, files, files2, values, addToast, refreshJobs, refreshSystem])

  const cancel = useCallback(() => {
    runId.current++                              // invalidate the in-flight run
    abortRef.current?.abort()
    comfyInterrupt().catch(() => {})             // stop the GPU work if it's a ComfyUI job
    cancelRun().catch(() => {})                  // stop local GPU work (Vectorize worker)
    setRunState('idle'); setError(''); setProgress(null)
    addToast('info', 'Run cancelled.')
  }, [addToast])

  // ---- actions ----
  const selectFeature = useCallback((id: string) => {
    if (id === activeId) return
    setActiveId(id); setAdvancedOpen(false); setRunState('idle'); setRecord(null); setError(''); setProgress(null)
  }, [activeId])

  const setVal = useCallback((name: string, v: any) => {
    setValues((s) => ({ ...s, [activeId]: { ...s[activeId], [name]: v } }))
  }, [activeId])

  const onUpload = useCallback((file: File) => {
    setFiles((s) => ({ ...s, [activeId]: file }))
    setPreviews((s) => {
      if (s[activeId]) URL.revokeObjectURL(s[activeId])   // free the prior preview
      return { ...s, [activeId]: URL.createObjectURL(file) }
    })
  }, [activeId])

  const onUpload2 = useCallback((file: File) => {          // the second image (design in Room Mockup)
    setFiles2((s) => ({ ...s, [activeId]: file }))
    setPreviews2((s) => {
      if (s[activeId]) URL.revokeObjectURL(s[activeId])
      return { ...s, [activeId]: URL.createObjectURL(file) }
    })
  }, [activeId])

  const downloadWeights = useCallback(() => {
    modelsDownload().then(() => { refreshModels(); addToast('info', 'Downloading depth weights…') }).catch(() => {})
  }, [refreshModels, addToast])

  const doComfy = useCallback((which: 'install' | 'download' | 'start' | 'restart' | 'krea2edit') => {
    const fn = which === 'install' ? comfyInstall : which === 'download' ? comfyDownload
      : which === 'restart' ? comfyRestart : which === 'krea2edit' ? comfyInstallKrea2Edit : comfyStart
    fn().then(refreshComfy).catch(() => {})
  }, [refreshComfy])

  // ---- live re-tune (relief, Clay mode): slider changes re-render the result in place ----
  // Live keys re-render a quick shaded preview (~0.3 s); ~0.9 s after the last change the
  // full heightmap + STL are rebuilt so downloads always match the sliders.
  const [tuning, setTuning] = useState(false)
  const valuesRef = useRef(values)
  valuesRef.current = values
  const tune = useRef({ job: '', live: '', final: '', busy: false, pendLive: false, pendFinal: false,
    tLive: 0 as any, tFinal: 0 as any })
  const CLAY_LIVE = ['clay_mix', 'clay_detail', 'clay_profile', 'clay_smooth', 'clay_pit', 'clay_curve',
    'flat_areas', 'groove', 'clay_base', 'low_relief', 'photo_detail',
    'ft_brightness', 'ft_contrast', 'ft_intensity', 'ft_highlights', 'ft_shadows', 'ft_midtones', 'carve_side']
  const CLAY_FINAL = [...CLAY_LIVE, 'relief_depth_mm', 'pixel_mm', 'out_size', 'stl_full', 'make_solid']
  const keyOf = (v: Record<string, any>, keys: string[]) => JSON.stringify(keys.map((k) => v?.[k]))

  const sendTune = useCallback(async (final: boolean) => {
    const t = tune.current
    if (t.busy) { if (final) t.pendFinal = true; else t.pendLive = true; return }
    const job = t.job
    const v = { ...(valuesRef.current['relief'] || {}) }
    if (keyOf(v, final ? CLAY_FINAL : CLAY_LIVE) === (final ? t.final : t.live)) return       // already done
    t.busy = true; setTuning(true)
    let retry = false
    try {
      const r = await retuneRelief(job, v, final)
      if (tune.current.job !== job) return
      if (final) {
        t.final = keyOf(v, CLAY_FINAL); t.live = keyOf(v, CLAY_LIVE)
        setRecord((rec) => (rec && rec.job === job ? { ...rec, ...r, input: rec.input } as RunRecord : rec))
        refreshJobs()
      } else {
        t.live = keyOf(v, CLAY_LIVE)
        setRecord((rec) => (rec && rec.job === job ? { ...rec, artifacts: { ...rec.artifacts, ...r.artifacts } } : rec))
      }
    } catch (e: any) {
      if (e instanceof BusyError) retry = true
      else { addToast('danger', `Live update failed: ${e.message || e}`); if (final) setFilesOld(false) }
    } finally {
      t.busy = false
      if (retry) { if (final) t.pendFinal = true; else t.pendLive = true; setTimeout(() => sendTune(final), 1000) }
      else if (t.pendLive) { t.pendLive = false; sendTune(false) }
      else if (t.pendFinal) { t.pendFinal = false; sendTune(true) }
      if (!t.busy) setTuning(false)
    }
  }, [addToast, refreshJobs])

  useEffect(() => {
    const t = tune.current
    const v = values['relief']
    const rec = record
    const ok = activeId === 'relief' && runState === 'result' && !!rec && rec.feature === 'relief'
      && ['clay', 'photo_relief'].includes(rec.meta?.params?.mode)
    if (!ok || !rec) { t.job = ''; setFilesOld(false); return }
    if (t.job !== rec.job) {               // a new result: its own settings are the baseline
      const base = { ...v, ...rec.meta.params }
      t.job = rec.job; t.live = keyOf(base, CLAY_LIVE); t.final = keyOf(base, CLAY_FINAL)
      t.pendLive = t.pendFinal = false
    }
    const liveChanged = keyOf(v, CLAY_LIVE) !== t.live
    const finalChanged = keyOf(v, CLAY_FINAL) !== t.final
    setFilesOld(finalChanged)
    if (liveChanged) { clearTimeout(t.tLive); t.tLive = setTimeout(() => sendTune(false), 120) }
    if (finalChanged) { clearTimeout(t.tFinal); t.tFinal = setTimeout(() => sendTune(true), 900) }
  }, [values, record, activeId, runState, sendTune])

  const rerun = useCallback((rec: RunRecord) => {
    setActiveId(rec.feature); setError(''); setProgress(null)
    if (rec.meta?.params) setValues((s) => ({ ...s, [rec.feature]: { ...s[rec.feature], ...rec.meta.params } }))
    setRecord({ ...rec, input: rec.input ?? '' }); setRunState('result')                // its files are still on the box: show and offer them again
  }, [])

  return {
    features, active, activeId, values: values[activeId] || {}, allValues: values,
    file: files[activeId] || null, preview: previews[activeId] || '',
    file2: files2[activeId] || null, preview2: previews2[activeId] || '',
    advancedOpen, setAdvancedOpen, historyOpen, setHistoryOpen, sysOpen, setSysOpen,
    runState, record, error, progress, elapsed, running, live, watching, watch, watchCancel, tuning, filesOld,
    comfy, models, system, jobs, toasts, bootErr,
    selectFeature, setVal, onUpload, onUpload2, generate, cancel, downloadWeights, doComfy, rerun, addToast,
  }
}

export type Studio = ReturnType<typeof useStudio>
