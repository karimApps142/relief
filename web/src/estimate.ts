// Time estimate for "Enlarge" with added detail (mirrors features/upscale._estimate_runs). It follows
// the settings and learns from real runs: cost = tiles x passes x steps x tile^2 = pixel-steps
// on the GPU; `c` (seconds per pixel-step) is kept per browser.
import type { RunRecord } from './api'

export type Dims = { w: number; h: number }
const passes = (scale: number): number[] => {
  let s = scale; const out: number[] = []
  while (s > 2.0 + 1e-6) { out.push(2); s /= 2 }
  out.push(Math.round(s * 1e4) / 1e4)
  return out
}
const runs = (W: number, H: number, scale: number, tile: number, seamFix: boolean): number => {
  let n = 0, tiles = 1, w = W, h = H
  for (const m of passes(scale)) {
    w *= m; h *= m
    tiles = Math.max(1, Math.ceil(w / tile)) * Math.max(1, Math.ceil(h / tile))
    n += tiles
  }
  return seamFix ? n + tiles : n
}
const limited = (d: Dims, limit: number): Dims => {
  const m = Math.max(d.w, d.h)
  return m > limit ? { w: (d.w * limit) / m, h: (d.h * limit) / m } : d
}
const KEY = 'relief.clarity.secPerPixelStep'
const known = () => Number(localStorage.getItem(KEY)) || 4e-7        // start: about an RTX 3060
const overhead = (finalUp: boolean) => 6 + (finalUp ? 8 : 0)          // loading + the last 4x step

export function clarityEstimate(v: Record<string, any>, dims: Dims | null): number | null {
  if (!dims) return null
  const tile = Number(v.tile ?? 1024), src = limited(dims, Number(v.source_limit ?? 1536))
  const cost = runs(src.w, src.h, Number(v.scale ?? 2), tile, v.seam_fix !== false) * Number(v.steps ?? 18) * tile * tile
  return cost * known() + overhead(v.final_upscale !== false)
}

/** Learn from a finished run. Its source size is worked out from its output size. */
export function clarityLearn(rec: RunRecord) {
  const p = rec.meta?.params, took = Number(rec.meta?.duration_s)
  const dm = String(rec.meta?.dimensions || '').match(/(\d+)\D+(\d+)/)
  if (!p || !(took > 3) || !dm) return
  const scale = Number(p.scale ?? 2), tile = Number(p.tile ?? 1024), finalUp = p.final_upscale !== false, k = scale * (finalUp ? 4 : 1)
  const cost = runs(+dm[1] / k, +dm[2] / k, scale, tile, p.seam_fix !== false) * Number(p.steps ?? 18) * tile * tile
  if (cost > 0) localStorage.setItem(KEY, String(known() * 0.5 + Math.max(1e-8, (took - overhead(finalUp)) / cost) * 0.5))
}

// Picking a preset fills the sliders; moving one of these sliders turns the preset to "custom".
export const CLARITY_PRESETS: Record<string, Record<string, any>> = {
  subtle: { creativity: 0.2, resemblance: 0.85, hdr: 5, detail_lora: 'more_details.safetensors' },
  balanced: { creativity: 0.35, resemblance: 0.6, hdr: 6, detail_lora: 'more_details.safetensors' },
  creative: { creativity: 0.55, resemblance: 0.45, hdr: 7, detail_lora: 'add_detail.safetensors' },
  max: { creativity: 0.7, resemblance: 0.35, hdr: 8, detail_lora: 'add_detail.safetensors' },
}
export const CLARITY_KEYS = ['creativity', 'resemblance', 'hdr', 'detail_lora']
