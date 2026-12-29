// Everything the UI knows about a tool beyond its server schema, in one place: the menu group,
// plain name, button text, which image-engine parts it needs, and how its settings are grouped.
// A tool that is missing here still works: it lands in "More" with its server name.
import type { ComfyStatus, FeatureSchema, ParamSpec } from './api'
import { featureIcon } from './icons'

export type EngineNeed = { models: keyof ComfyStatus; node: string; nodeNeeded: boolean; what: string; size: string }
export type SectionSpec = { id: string; title: string; keys: string[]; open?: boolean; live?: boolean }
export type Tool = {
  group: string
  name: string            // menu and title
  blurb: string           // one line beside the title
  action: string          // the main button
  done: string            // toast when it is ready
  start?: string          // empty window: heading
  startText?: string      // empty window: one line under it
  need?: EngineNeed       // image-engine parts (comfy tools)
  compare?: boolean       // open on a before/after view
  next?: string[]         // tools offered first under "Use in…"
  second?: boolean        // "Use in…" fills its second picture (the design, not the room)
  must?: string           // a text setting that may not be empty
  sections?: SectionSpec[]
}

const CORE: EngineNeed = { models: 'models', node: 'gguf', nodeNeeded: false, what: 'picture models', size: '11.7 GB' }
const LIGHT: EngineNeed = { models: 'relight_models', node: 'iclight', nodeNeeded: true, what: 'light models', size: '3.7 GB' }
const SHAPE: EngineNeed = { models: 'hunyuan3d_models', node: 'hy3dwrap', nodeNeeded: true, what: '3D model', size: '4.9 GB' }
const CLARITY: EngineNeed = { models: 'clarity_models', node: 'usdu', nodeNeeded: true, what: 'detail models', size: '3.5 GB' }
const EDIT: EngineNeed = { models: 'qwen_edit_models', node: 'gguf', nodeNeeded: true, what: 'picture-editing models', size: '19 GB' }

export const GROUPS = ['Make a relief', 'Prepare a picture', 'Create', 'Show a customer', 'More']

export const FINE_TUNE = ['ft_brightness', 'ft_contrast', 'ft_intensity', 'ft_highlights', 'ft_shadows', 'ft_midtones']

export const TOOLS: Record<string, Tool> = {
  relief: {
    group: 'Make a relief', name: 'Picture to relief', blurb: 'Height map and STL for your CNC', action: 'Make relief', done: 'Relief ready',
    start: 'Drop your picture here', startText: 'Use a grey clay picture for the best result, or a normal photo.',
    next: ['room_mockup', 'apply_texture', 'upscale'],
    sections: [
      { id: 'size', title: 'Size', keys: ['pixel_mm', 'relief_depth_mm'], open: true },
      { id: 'shape', title: 'Shape', keys: ['depth_model', 'da3_variant', 'tile_detail', 'face_crop', 'clay_profile', 'photo_detail', 'clay_detail', 'clay_smooth', 'flat_areas', 'groove', 'clay_mix', 'clay_pit', 'clay_curve', 'clay_base', 'low_relief'], open: true, live: true },
      { id: 'tune', title: 'Fine tune', keys: FINE_TUNE, open: true, live: true },
      { id: 'files', title: 'File options', keys: ['carve_side', 'out_size', 'stl_full', 'make_solid'] },
      { id: 'reading', title: 'How the picture is read', keys: ['picture_kind', 'background', 'clay_model', 'clay_tiles', 'clay_res'] },
    ],
  },
  portrait: { group: 'Make a relief', name: 'Portrait relief', blurb: 'For a photo of a face: evens out the light first', action: 'Make portrait relief', done: 'Portrait relief ready', start: 'Drop a photo of a face', startText: 'Shadows are removed before the relief is made.', need: LIGHT },
  relief_ai: { group: 'Make a relief', name: 'AI relief', blurb: 'AI repaints a photo as a height map (no STL)', action: 'Make AI relief', done: 'AI relief ready', start: 'Drop a photo here', startText: 'The AI turns it into a detailed grey height map.', need: EDIT, next: ['relief'] },
  mesh_relief: { group: 'Make a relief', name: '3D model to relief', blurb: 'Flattens an STL, OBJ, GLB or PLY into a relief', action: 'Make relief', done: 'Relief ready', start: 'Drop a 3D model here', startText: 'STL, OBJ, GLB or PLY.' },
  depthmap: { group: 'Make a relief', name: 'Depth map', blurb: 'Raw depth and surface direction of a photo', action: 'Make depth map', done: 'Depth map ready', start: 'Drop a picture here', startText: 'You get a 16-bit depth map, a heat map and a 3D view.' },
  cutout: { group: 'Prepare a picture', name: 'Remove background', blurb: 'Keeps the subject, clears the rest', action: 'Remove background', done: 'Background removed', start: 'Drop a picture here', startText: 'The background becomes transparent, black or white.', next: ['relief', 'upscale'] },
  relight: { group: 'Prepare a picture', name: 'Even out light', blurb: 'Removes hard shadows from a portrait', action: 'Change light', done: 'Light changed', start: 'Drop a portrait here', startText: 'Hard shadows would be carved as wrong depth. This removes them.', need: LIGHT, compare: true, next: ['relief', 'portrait'] },
  face_restore: { group: 'Prepare a picture', name: 'Repair faces', blurb: 'Sharper eyes, skin and hair', action: 'Repair faces', done: 'Faces repaired', start: 'Drop a photo with a face', startText: 'Good for old, small or blurry photos.', compare: true, next: ['relief', 'upscale'] },
  upscale: { group: 'Prepare a picture', name: 'Enlarge', blurb: 'About 4 times larger, true to the original', action: 'Enlarge', done: 'Picture enlarged', start: 'Drop a small picture here', startText: 'It becomes about 4 times larger.', need: CORE, compare: true, next: ['relief', 'cutout'] },
  clarity: { group: 'Prepare a picture', name: 'Enlarge + add detail', blurb: 'AI invents fine detail while enlarging', action: 'Enlarge and add detail', done: 'Picture enlarged', start: 'Drop a picture here', startText: 'New fine detail is invented, so small things can change.', need: CLARITY, compare: true, next: ['relief', 'cutout'] },
  image_edit: { group: 'Prepare a picture', name: 'Edit with words', blurb: 'Say what to change in the picture', action: 'Edit picture', done: 'Picture edited', start: 'Drop a picture here', startText: 'Then write what to change on the right.', need: EDIT, compare: true, next: ['relief', 'cutout'] },
  text2img: { group: 'Create', name: 'Text to picture', blurb: 'Describe a picture and get it', action: 'Create picture', done: 'Picture ready', must: 'prompt', start: 'Describe your picture', startText: 'Write it in the box on the right, then press Create picture.', need: CORE, next: ['relief', 'image_edit'] },
  img2img: { group: 'Create', name: 'Restyle a picture', blurb: 'A new picture based on yours', action: 'Restyle picture', done: 'Picture ready', start: 'Drop a picture here', startText: 'Then describe the new look on the right.', need: CORE, compare: true, next: ['relief', 'cutout'] },
  image3d: { group: 'Create', name: 'Picture to 3D model', blurb: 'A full 3D model you can turn around', action: 'Make 3D model', done: '3D model ready', start: 'Drop a picture of one object', startText: 'You get GLB, OBJ, STL and PLY files.', need: SHAPE },
  image2svg: { group: 'Create', name: 'Picture to SVG', blurb: 'Clean cutting lines from a logo or drawing', action: 'Make SVG', done: 'SVG ready', start: 'Drop a logo or drawing', startText: 'For laser, V-carving and signs. Not for photos.' },
  room_mockup: { group: 'Show a customer', name: 'Room mockup', blurb: 'Your design on a wall in a real room', action: 'Place in room', done: 'Mockup ready', second: true, need: EDIT, compare: true, next: ['upscale'] },
  apply_texture: { group: 'Show a customer', name: 'Try a material', blurb: 'Your carving in wood, marble or any sample', action: 'Apply material', done: 'Material applied', need: EDIT, compare: true, next: ['room_mockup'] },
  text2speech: { group: 'More', name: 'Text to speech', blurb: 'Reads your text aloud', action: 'Read aloud', done: 'Speech ready', must: 'text', start: 'Write the text to read', startText: 'Type it on the right and choose a voice.' },
}

export function toolOf(f: { id: string; name: string; description?: string; engine?: string }): Tool {
  return TOOLS[f.id] || {
    group: 'More', name: f.name, blurb: f.description || '', action: 'Start', done: `${f.name} ready`,
    start: 'Drop a picture here', need: f.engine === 'comfy' ? CORE : undefined,
  }
}
const ICONS: Record<string, string> = { relief: 'mountain', mesh_relief: 'relief', relief_ai: 'brain' }      // so no two look alike
export const iconOf = (f: { id: string; icon: string }) => ICONS[f.id] || featureIcon(f.icon)
export const toolName = (id: string, fallback: string) => TOOLS[id]?.name || fallback

// ---- image engine: what a tool still misses ----
export type EngineState = 'none' | 'checking' | 'setup' | 'stopped' | 'ready'
export function engineState(f: FeatureSchema | null, c: ComfyStatus | null): EngineState {
  if (!f || f.engine !== 'comfy') return 'none'
  if (!c) return 'checking'
  const n = toolOf(f).need || CORE
  if (!c.installed || !modelsReady(n, c) || (n.nodeNeeded && !c.nodes?.[n.node])) return 'setup'
  return c.running ? 'ready' : 'stopped'
}
export const needModels = (n: EngineNeed, c: ComfyStatus) => Object.entries((c[n.models] as Record<string, boolean>) || {})
export function modelsReady(n: EngineNeed, c: ComfyStatus) {
  const m = needModels(n, c)
  return m.length > 0 && m.every(([, ok]) => ok)
}

// ---- artifacts ----
export const ART: Record<string, string> = {
  relief3d: '3D', preview3d: '3D', heat3d: '3D heat map', heightmap: 'Height map', shaded: 'Shaded', image: 'Result', stl: 'STL', depth_16bit: 'Depth map, 16-bit',
  depth_preview: 'Depth preview', normal: 'Surface direction', relief_heat: 'Heat map', depth_heat: 'Heat map', audio: 'Speech', depth_map: 'Depth map',
  relief_16bit: 'Relief, 16-bit', svg: 'SVG', svg_original: 'SVG as drawn by AI', mask: 'Mask', cutout: 'Cutout', glb: '3D model', obj: 'OBJ', ply: 'PLY',
  restored: 'Result', relit: 'Light evened out', model_glb: '3D model', model_obj: 'OBJ', model_stl: 'STL', model_ply: 'PLY',
}
export const artName = (k: string) => ART[k] || k.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase())
export type ArtKind = 'glb' | 'image' | 'audio' | 'file'
export function kindOf(url: string): ArtKind {
  const u = url.toLowerCase().split('?')[0]
  if (/\.(glb|gltf)$/.test(u)) return 'glb'
  if (/\.(png|jpg|jpeg|webp|svg)$/.test(u)) return 'image'
  if (/\.(wav|mp3|flac|ogg|m4a)$/.test(u)) return 'audio'
  return 'file'
}
export const extOf = (url: string) => (url.split('?')[0].split('.').pop() || '').toUpperCase()
/** A small version of a job picture. Servers without this option send the full file. */
export const small = (url: string, w: number) => (/\/api\/jobs\/.*\.(png|jpe?g|webp)(\?|$)/i.test(url) ? `${url}${url.includes('?') ? '&' : '?'}w=${w}` : url)

// ---- settings: shorter or plainer names than the server's ----
const LABELS: Record<string, string> = {
  delight: 'Even out light first', upscale: 'Enlarge first', clarity_upscale: 'Enlarge and add detail after', pure_depth: 'Raw depth only', normals: 'Add surface detail',
  normal_source: 'Detail from', cutout_design: 'Cut out the design first', fidelity: 'Stay close to original', black_bg: 'Black background', make_solid: 'Solid STL (3D printing)',
  relief_depth_mm: 'Depth', stl_full: 'Full-size STL', quant: 'Model size', denoise: 'Change amount', ref_strength: 'Style strength', final_upscale: 'Enlarge 4× at the end',
  colormap: 'Heat map colours', seed: 'Seed', resolution: 'Detail', 'text2img.prompt': 'Describe the picture', 'img2img.prompt': 'Describe the new look',
  'image_edit.prompt': 'What should change?', 'room_mockup.prompt': 'Where to place it (optional)', 'text2speech.text': 'Text to read', 'relief.mode': 'Your picture is a',
}
export const labelOf = (fid: string, p: ParamSpec) => LABELS[`${fid}.${p.name}`] || LABELS[p.name] || p.label

// ---- settings: visibility ----
export function effective(f: FeatureSchema, values: Record<string, any>, name: string) {
  const v = values[name]
  return v === undefined ? f.params.find((x) => x.name === name)?.default : v
}
// Shown only if its condition holds AND the setting it depends on is itself shown.
export function isVisible(f: FeatureSchema, values: Record<string, any>, p: ParamSpec, seen: string[] = []): boolean {
  const holds = (c: NonNullable<ParamSpec['depends_on']>): boolean => {
    if (c.or && holds(c.or)) return true
    const parent = f.params.find((x) => x.name === c.param)
    if (parent && !seen.includes(parent.name) && !isVisible(f, values, parent, [...seen, p.name])) return false
    return (Array.isArray(c.value) ? c.value : [c.value]).includes(effective(f, values, c.param))
  }
  return !p.depends_on || holds(p.depends_on)
}
