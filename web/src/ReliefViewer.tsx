import { useEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { Icon } from './icons'
import { Poster } from './ui'

// Large studio-lit 3D view of a relief plate. `url` is either the packed height picture
// written by Clay mode (`relief3d.webp`, before that `.png`: R = high byte, G = low byte of the 16-bit height)
// or, for older results, a preview GLB. The mesh follows that picture closely (up to MESH_MAX
// points), and its shading, shadows and colours come from textures of the same size, so fine
// carving looks as crisp as the heightmap itself. Everything is rebuilt when `url` or `depthRatio` changes;
// the camera stays where the user left it, so live slider updates don't jump.

export type ViewStyle = 'color' | 'gold'
const STYLE_KEY = 'relief.viewStyle'

type Props = {
  url: string
  depthRatio: number        // relief depth ÷ plate width (both in mm)
  busy?: boolean
  poster?: string             // small picture shown until the 3D data is here
  children?: React.ReactNode  // more buttons for the lower right corner
}

async function loadHeights(url: string): Promise<Heights> {
  const blob = await (await fetch(url)).blob()
  const bmp = await createImageBitmap(blob, { colorSpaceConversion: 'none', premultiplyAlpha: 'none' })
  const c = document.createElement('canvas')
  c.width = bmp.width; c.height = bmp.height
  const ctx = c.getContext('2d', { willReadFrequently: true })!
  ctx.drawImage(bmp, 0, 0)
  const px = ctx.getImageData(0, 0, bmp.width, bmp.height).data
  const z = new Float32Array(bmp.width * bmp.height)
  for (let i = 0; i < z.length; i++) z[i] = (px[i * 4] * 256 + px[i * 4 + 1]) / 65535
  bmp.close()
  return { w: c.width, h: c.height, z }
}

type Heights = { w: number; h: number; z: Float32Array }
const MESH_MAX = 1.6e6         // most points in the mesh; a much coarser one gives saw-tooth edges

// Fewer points for the mesh when there are more than MESH_MAX (blended between neighbours).
function thin(d: Heights): Heights {
  const { w, h, z } = d, f = Math.sqrt((w * h) / MESH_MAX)
  if (f <= 1) return d
  const W = Math.round(w / f), H = Math.round(h / f), out = new Float32Array(W * H)
  for (let y = 0; y < H; y++) {
    const v = (y * (h - 1)) / (H - 1), y0 = Math.min(h - 2, v | 0), b = v - y0, m = y0 * w
    for (let x = 0; x < W; x++) {
      const u = (x * (w - 1)) / (W - 1), x0 = Math.min(w - 2, u | 0), a = u - x0, i = m + x0
      out[y * W + x] = (z[i] * (1 - a) + z[i + 1] * a) * (1 - b) + (z[i + w] * (1 - a) + z[i + w + 1] * a) * b
    }
  }
  return { w: W, h: H, z: out }
}

// The relief surface only (no base slab or walls, like the STL): width 1, centred on the
// origin, facing +Z. The material is double-sided so the back is not see-through.
function surfaceGeometry({ w, h, z }: Heights, plateH: number, depth: number): THREE.BufferGeometry {
  const pos = new Float32Array(w * h * 3), uv = new Float32Array(w * h * 2)
  for (let i = 0; i < w * h; i++) {
    const u = (i % w) / (w - 1), v = Math.floor(i / w) / (h - 1)
    pos[i * 3] = u - 0.5
    pos[i * 3 + 1] = plateH * (0.5 - v)                       // image row 0 at the top
    pos[i * 3 + 2] = z[i] * depth
    uv[i * 2] = u; uv[i * 2 + 1] = v
  }
  const faces = (step: number) => {                        // every point, or every `step`-th one
    const cols: number[] = [], rows: number[] = []
    for (let x = 0; x < w - 1; x += step) cols.push(x)
    for (let y = 0; y < h - 1; y += step) rows.push(y)
    cols.push(w - 1); rows.push(h - 1)
    const idx = new Uint32Array((cols.length - 1) * (rows.length - 1) * 6)
    let n = 0
    for (let j = 1; j < rows.length; j++) for (let i = 1; i < cols.length; i++) {
      const a = rows[j - 1] * w + cols[i - 1], b = rows[j - 1] * w + cols[i], c = rows[j] * w + cols[i - 1], d = rows[j] * w + cols[i]
      idx[n++] = a; idx[n++] = c; idx[n++] = b
      idx[n++] = b; idx[n++] = c; idx[n++] = d
    }
    return new THREE.BufferAttribute(idx, 1)
  }
  const g = new THREE.BufferGeometry()
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3))
  g.setAttribute('uv', new THREE.BufferAttribute(uv, 2))
  const flat = new Int8Array(w * h * 4)                    // plain "facing you" normals; the real ones come from the
  for (let i = 2; i < flat.length; i += 4) flat[i] = 127    // normal texture, but the gold material fails without any
  g.setAttribute('normal', new THREE.BufferAttribute(flat, 4, true))
  g.setIndex(faces(1))
  if (w * h > 5e5) {                                       // the lighter one, for turning on a slow graphics chip
    const c = new THREE.BufferGeometry()
    for (const k of ['position', 'uv', 'normal']) c.setAttribute(k, g.getAttribute(k))
    c.setIndex(faces(2))
    g.userData.coarse = c
  }
  return g
}

const free = (g: THREE.BufferGeometry) => { g.userData.coarse?.dispose(); g.dispose() }

function texture(data: Uint8Array | Uint16Array, w: number, h: number, type: THREE.TextureDataType, space: string): THREE.DataTexture {
  const t = new THREE.DataTexture(data as any, w, h, THREE.RGBAFormat, type)
  t.colorSpace = space as any
  t.minFilter = THREE.LinearMipmapLinearFilter; t.magFilter = THREE.LinearFilter
  t.generateMipmaps = true; t.anisotropy = 16; t.needsUpdate = true
  return t
}

// Normals (object space, half float so big smooth domes show no steps) and height colours,
// one texel per height pixel.
function surfaceTextures(d: Heights, depth: number): { normal: THREE.DataTexture; color: THREE.DataTexture; grey: THREE.DataTexture; shine: THREE.DataTexture } {
  const { w, h, z } = d, k = depth * (w - 1) / 2, H16 = THREE.DataUtils.toHalfFloat
  const n = new Uint16Array(w * h * 4), nz = new Float32Array(w * h), one = H16(1)
  for (let y = 0; y < h; y++) {
    const u = (y ? y - 1 : 0) * w, m = y * w, l = (y < h - 1 ? y + 1 : y) * w
    for (let x = 0; x < w; x++) {
      const gx = (z[m + (x < w - 1 ? x + 1 : x)] - z[m + (x ? x - 1 : 0)]) * k, gy = (z[l + x] - z[u + x]) * k
      const q = 1 / Math.sqrt(1 + gx * gx + gy * gy), i = m + x
      nz[i] = q
      // stored as 0..1 like any normal map; image y points down, world y up
      n[i * 4] = H16(0.5 - 0.5 * gx * q); n[i * 4 + 1] = H16(0.5 + 0.5 * gy * q); n[i * 4 + 2] = H16(0.5 + 0.5 * q); n[i * 4 + 3] = one
    }
  }
  const light = lightMap(d, depth), g = new Uint8Array(w * h * 4), sh = new Uint8Array(w * h * 4)
  for (let i = 0; i < light.length; i++) { const v = Math.min(255, light[i] * 200); g[i * 4] = g[i * 4 + 1] = g[i * 4 + 2] = v; g[i * 4 + 3] = 255; sh[i * 4] = 255 * smooth(0.72, 1, light[i]) }
  return {
    normal: texture(n, w, h, THREE.HalfFloatType, THREE.NoColorSpace),
    color: texture(heightColors(d, nz, light), w, h, THREE.UnsignedByteType, THREE.SRGBColorSpace),
    grey: texture(g, w, h, THREE.UnsignedByteType, THREE.NoColorSpace),       // the same light for the gold look
    shine: texture(sh, w, h, THREE.UnsignedByteType, THREE.NoColorSpace),     // no glints in grooves and at the foot of walls
  }
}

// One box blur (running sums, edges repeated); two of them are close to a round blur.
function blur({ w, h, z }: Heights, r: number): Float32Array {
  const t = new Float32Array(w * h), out = new Float32Array(w * h), k = 1 / (2 * r + 1)
  for (let y = 0; y < h; y++) {
    const m = y * w, e = m + w - 1
    let s = z[m] * r
    for (let x = 0; x < r; x++) s += z[Math.min(e, m + x)]
    for (let i = m; i <= e; i++) { s += z[Math.min(e, i + r)]; t[i] = s * k; s -= z[Math.max(m, i - r)] }
  }
  const sum = new Float64Array(w)
  for (let j = -r - 1; j < r; j++) { const m = Math.min(h - 1, Math.max(0, j)) * w; for (let x = 0; x < w; x++) sum[x] += t[m + x] }
  for (let y = 0; y < h; y++) {
    const m = y * w, a = Math.min(h - 1, y + r) * w, b = Math.max(0, y - r - 1) * w
    for (let x = 0; x < w; x++) { sum[x] += t[a + x] - t[b + x]; out[m + x] = sum[x] * k }
  }
  return out
}

// How much light reaches each point (1 = normal). Worked out from the heights alone, so it shows
// the real shape and nothing else: a shadow from the upper left like the key light, darker
// grooves and inner corners, slightly brighter crests. Heights are taken in texels.
function lightMap(d: Heights, depth: number): Float32Array {
  const { w, h, z } = d, tall = depth * (w - 1), out = new Float32Array(w * h).fill(1)
  // shadow: the height of the shadow's upper edge is carried on row by row, dropping as it goes
  const DX = 0.86, DROP = 1.25, fade = Math.max(0.6, w / 500)
  let up = new Float32Array(w), row = new Float32Array(w)
  for (let y = 0; y < h; y++) {
    for (let x = 0, i = y * w; x < w; x++, i++) {
      const q = z[i] * tall
      const s = y && x ? up[x - 1] * DX + up[x] * (1 - DX) - DROP : 0
      row[x] = Math.max(q, s)
      if (s > q) out[i] = 1 - 0.5 * Math.min(1, (s - q) / fade)
    }
    [up, row] = [row, up]
  }
  for (const [part, dark, light] of [[1 / 700, 0.28, 0.26], [1 / 180, 0.3, 0.1], [1 / 45, 0.24, 0]]) {
    const r = Math.max(1, Math.round(w * part)), b = blur({ w, h, z: blur(d, r) }, r), k = tall / (r * 1.6)
    for (let i = 0; i < out.length; i++) {
      const e = (z[i] - b[i]) * k
      out[i] *= e < 0 ? 1 - dark * (-e / (0.35 - e)) : 1 + light * (e / (0.35 + e))
    }
  }
  return out
}

// CNC-software look (ArtCAM / JDPaint style): colour by height, low = teal, middle =
// green, top = copper; steep walls darkened so every shape gets an outline; the flat
// background gets a soft teal gradient, lighter towards the top right.
const RAMP: Array<[number, string]> = [
  [0.0, '#2f8f9f'], [0.02, '#2f8f9f'], [0.05, '#2c7d55'], [0.35, '#3f9f5e'],
  [0.6, '#6cb36c'], [0.72, '#b5906c'], [0.85, '#cf8259'], [1.0, '#dc9266'],
]
const RAMP_C = RAMP.map(([t, hex]) => [t, new THREE.Color(hex)] as [number, THREE.Color])
const BG_DARK = new THREE.Color('#25707e'), BG_LIGHT = new THREE.Color('#58d7ec')
const smooth = (a: number, b: number, x: number) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t) }

const toSRGB = Uint8Array.from({ length: 4096 }, (_, i) => { const x = i / 4095; return Math.round(255 * (x <= 0.0031308 ? 12.92 * x : 1.055 * x ** (1 / 2.4) - 0.055)) })

function heightColors({ w, h, z }: Heights, nz: Float32Array, light?: Float32Array): Uint8Array {
  const out = new Uint8Array(w * h * 4)
  // colour by RANK among the subject's heights (not raw height), so the colours spread
  // over the subject whatever its height curve: lower half green, top third copper
  const BINS = 1024, hist = new Float32Array(BINS)
  let nSub = 0
  for (let i = 0; i < z.length; i++) if (z[i] > 0.02) { hist[Math.min(BINS - 1, Math.floor(z[i] * BINS))]++; nSub++ }
  const ramp = new Float32Array((BINS + 1) * 3), c = new THREE.Color()    // height -> linear RGB
  for (let b = 0, acc = 0; b <= BINS; b++) {
    acc += b < BINS ? hist[b] : 0
    const v = b / BINS > 0.02 ? 0.05 + 0.95 * (nSub ? acc / nSub : b / BINS) : b / BINS
    let k = 1
    while (k < RAMP_C.length - 1 && v > RAMP_C[k][0]) k++
    const [t0, c0] = RAMP_C[k - 1], [t1, c1] = RAMP_C[k]
    c.copy(c0).lerp(c1, Math.min(1, Math.max(0, (v - t0) / (t1 - t0 || 1)))).toArray(ramp, b * 3)
  }
  const D = BG_DARK.toArray(), L = BG_LIGHT.toArray()
  for (let y = 0, i = 0; y < h; y++) for (let x = 0; x < w; x++, i++) {
    const e = Math.min(1, Math.max(0, z[i])) * BINS, b = Math.min(BINS - 1, e | 0) * 3, t = Math.min(1, e - b / 3)
    const g = 1 - smooth(0.0, 0.03, z[i])                                 // 1 on the flat background
    const f = g > 0 ? smooth(0.1, 1.3, x / (w - 1) * 0.8 + (1 - y / (h - 1 || 1)) * 0.7) : 0
    const shade = (0.28 + 0.72 * smooth(0.18, 0.8, nz[i])) * (light ? light[i] : 1)     // steep walls -> dark outline
    for (let q = 0; q < 3; q++) {
      const v = ramp[b + q] * (1 - t) + ramp[b + 3 + q] * t
      out[i * 4 + q] = toSRGB[Math.min(4095, ((v * (1 - g) + (D[q] + (L[q] - D[q]) * f) * g) * shade * 4095) | 0)]
    }
    out[i * 4 + 3] = 255
  }
  return out
}

// A preview GLB brings no colours and often no normals: colour its points by height the same way.
function colorMesh(m: THREE.Mesh, lo: number, hi: number) {
  const g = m.geometry
  if (!g.getAttribute('normal')) g.computeVertexNormals()
  const pos = g.getAttribute('position'), nor = g.getAttribute('normal'), n = pos.count
  const z = new Float32Array(n), nz = new Float32Array(n), rgb = new Float32Array(n * 3), c = new THREE.Color()
  for (let i = 0; i < n; i++) { z[i] = (pos.getZ(i) - lo) / (hi - lo || 1); nz[i] = Math.abs(nor.getZ(i)) }
  const b = heightColors({ w: n, h: 1, z }, nz)
  for (let i = 0; i < n; i++) c.setRGB(b[i * 4] / 255, b[i * 4 + 1] / 255, b[i * 4 + 2] / 255, THREE.SRGBColorSpace).toArray(rgb, i * 3)
  g.setAttribute('color', new THREE.BufferAttribute(rgb, 3))
}

export default function ReliefViewer({ url, depthRatio, busy, poster, children }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const [style, setStyle] = useState<ViewStyle>(() => (localStorage.getItem(STYLE_KEY) as ViewStyle) || 'color')
  const styleRef = useRef(style)
  const api = useRef<{
    scene: THREE.Scene; camera: THREE.PerspectiveCamera; controls: OrbitControls
    mats: Record<ViewStyle, THREE.MeshStandardMaterial | THREE.MeshPhongMaterial>; mesh: THREE.Object3D | null; plateH: number
    home: () => void; applyStyle: (s: ViewStyle) => void; redraw: () => void
  } | null>(null)
  const data = useRef<({ url: string } & Heights) | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const depthRatioRef = useRef(depthRatio)
  depthRatioRef.current = depthRatio
  useEffect(() => {
    styleRef.current = style
    localStorage.setItem(STYLE_KEY, style)
    api.current?.applyStyle(style)
  }, [style])

  // renderer, lights, controls: once
  useEffect(() => {
    const el = host.current!
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
    renderer.setPixelRatio(2)                            // on an ordinary screen this draws 4 points per pixel: cleaner edges
    renderer.toneMapping = THREE.ACESFilmicToneMapping
    renderer.toneMappingExposure = 0.9
    renderer.outputColorSpace = THREE.SRGBColorSpace
    el.appendChild(renderer.domElement)
    renderer.domElement.style.display = 'block'

    const scene = new THREE.Scene()
    const pmrem = new THREE.PMREMGenerator(renderer)
    const env = pmrem.fromScene(new RoomEnvironment(), 0.04).texture
    scene.environment = env
    scene.environmentIntensity = 0.6
    const key = new THREE.DirectionalLight(0xfff1e0, 2.0)   // light from the upper left
    key.position.set(-1.2, 1.4, 1.1)
    const rim = new THREE.DirectionalLight(0xbfd4ff, 0.6)
    rim.position.set(1.3, -0.6, 0.8)
    const hemi = new THREE.HemisphereLight(0xfff1dc, 0x1a1410, 0.25)
    scene.add(key, rim, hemi)

    const camera = new THREE.PerspectiveCamera(30, 1, 0.01, 50)
    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.08
    controls.minDistance = 0.35
    controls.maxDistance = 6
    const home = () => {                                 // straight on, the plate filling the view
      const a = api.current
      const ph = a?.plateH || 1
      const t = Math.tan(THREE.MathUtils.degToRad(camera.fov / 2))
      const dist = 1.06 * Math.max(ph / 2 / t, 0.5 / (t * camera.aspect)) + depthRatioRef.current
      controls.target.set(0, 0, 0)
      camera.position.set(0, 0, dist)
      camera.up.set(0, 1, 0)
      controls.update()
    }

    const mats: Record<ViewStyle, THREE.MeshStandardMaterial | THREE.MeshPhongMaterial> = {
      gold: new THREE.MeshStandardMaterial({ color: 0xd0964b, metalness: 0.58, roughness: 0.34, side: THREE.DoubleSide }),
      color: new THREE.MeshPhongMaterial({ shininess: 95, specular: 0x585858, side: THREE.DoubleSide }),
    }
    let dirty = true                                     // draw only when something changed
    const redraw = () => { dirty = true }
    const applyStyle = (s: ViewStyle) => {
      const color = s === 'color'
      renderer.toneMapping = color ? THREE.NoToneMapping : THREE.ACESFilmicToneMapping
      key.intensity = color ? 2.55 : 2.6
      rim.intensity = color ? 0.35 : 0.6
      hemi.intensity = color ? 1.05 : 0.3
      hemi.groundColor.set(color ? 0x3a4a4a : 0x1a1410)
      scene.environmentIntensity = color ? 0 : 0.6
      const m = api.current?.mesh
      m?.traverse((o) => { if ((o as THREE.Mesh).isMesh) (o as THREE.Mesh).material = mats[s] })
      Object.values(mats).forEach((x) => { x.needsUpdate = true })
      redraw()
    }
    api.current = { scene, camera, controls, mats, mesh: null, plateH: 1, home, applyStyle, redraw }
    applyStyle(styleRef.current)
    home()

    const size = () => {
      const w = el.clientWidth, h = el.clientHeight
      if (!w || !h) return
      renderer.setSize(w, h, false)
      renderer.domElement.style.width = '100%'; renderer.domElement.style.height = '100%'
      camera.aspect = w / h
      camera.updateProjectionMatrix()
      redraw()
    }
    const ro = new ResizeObserver(size)
    ro.observe(el); size()
    // While the view moves, a slow graphics chip gets the lighter mesh; the full one is back when it stops.
    let raf = 0, last = 0, pace = 16, slow = false, moving = false
    const loop = (now = 0) => {
      const move = controls.update()
      if (move && moving && !slow) { pace += (Math.min(100, now - last) - pace) * 0.15; slow = pace > 24 }
      last = now
      if (move || moving || dirty) {
        dirty = false; moving = move
        const m = api.current?.mesh as THREE.Mesh | null, light = slow && move && m?.geometry?.userData.coarse, full = m?.geometry
        if (light) m!.geometry = light
        renderer.render(scene, camera)
        if (light) m!.geometry = full!
      }
      raf = requestAnimationFrame(loop)
    }
    loop()
    return () => {
      cancelAnimationFrame(raf); ro.disconnect(); controls.dispose()
      const m = api.current?.mesh as THREE.Mesh | null
      if (m?.geometry) free(m.geometry); Object.values(mats).forEach((x) => { x.normalMap?.dispose(); x.map?.dispose(); if ('specularMap' in x) x.specularMap?.dispose(); x.dispose() }); env.dispose(); pmrem.dispose(); renderer.dispose()
      el.removeChild(renderer.domElement)
      api.current = null
    }
  }, [])

  // mesh: on each new height texture (or depth change)
  useEffect(() => {
    let alive = true
    const a = api.current
    if (!a || !url) return
    const swap = (obj: THREE.Object3D, plateH: number) => {
      const first = !a.mesh
      if (a.mesh) {
        a.scene.remove(a.mesh)
        a.mesh.traverse((o) => { if ((o as THREE.Mesh).isMesh) free((o as THREE.Mesh).geometry) })
      }
      a.mesh = obj; a.scene.add(obj); a.plateH = plateH
      obj.traverse((o) => { if ((o as THREE.Mesh).isMesh) (o as THREE.Mesh).material = a.mats[styleRef.current] })
      if (first) a.home()                                // later live updates keep the camera
      a.redraw()
      setLoading(false); setError('')
    }
    const isGlb = /\.glb(\?|$)/i.test(url)
    if (isGlb) {
      new GLTFLoader().load(url, (gltf) => {
        if (!alive) return
        for (const m of [a.mats.gold, a.mats.color]) { m.normalMap = null; m.map = null; if ('specularMap' in m) m.specularMap = null; m.needsUpdate = true }   // a GLB has its own normals
        a.mats.color.vertexColors = true
        const root = gltf.scene
        const box = new THREE.Box3().setFromObject(root)
        root.traverse((o) => { if ((o as THREE.Mesh).isMesh) colorMesh(o as THREE.Mesh, box.min.z, box.max.z) })
        const s = 1 / Math.max(1e-6, box.max.x - box.min.x)
        const c = box.getCenter(new THREE.Vector3())
        root.scale.setScalar(s)
        root.position.set(-c.x * s, -c.y * s, -box.max.z * s + depthRatio)
        swap(root, (box.max.y - box.min.y) * s)
      }, undefined, () => { if (alive) { setError('Could not load the 3D preview.'); setLoading(false) } })
      return () => { alive = false }
    }
    const build = (d: Heights) => {
      if (!alive) return
      const plateH = (d.h - 1) / (d.w - 1), { normal, color, grey, shine } = surfaceTextures(d, depthRatio)
      const old = [a.mats.gold.normalMap, a.mats.gold.map, a.mats.color.map, (a.mats.color as THREE.MeshPhongMaterial).specularMap]
      for (const m of [a.mats.gold, a.mats.color]) { m.normalMap = normal; m.normalMapType = THREE.ObjectSpaceNormalMap; m.needsUpdate = true }
      a.mats.color.map = color; a.mats.gold.map = grey; (a.mats.color as THREE.MeshPhongMaterial).specularMap = shine; a.mats.color.vertexColors = false
      old.forEach((t) => t?.dispose())
      swap(new THREE.Mesh(surfaceGeometry(thin(d), plateH, depthRatio), a.mats[styleRef.current]), plateH)
    }
    if (data.current && data.current.url === url) build(data.current)
    else {
      if (!a.mesh) setLoading(true)
      loadHeights(url).then((d) => { data.current = { url, ...d }; build(d) })
        .catch(() => { if (alive) { setError('Could not load the 3D preview.'); setLoading(false) } })
    }
    return () => { alive = false }
  }, [url, depthRatio])

  return (
    <div className="fill">
      <div ref={host} className="fill" style={{ cursor: 'grab' }} role="img" aria-label="3D view of the relief" />
      {loading && poster && <Poster src={poster} />}
      {(error || (loading && !poster)) && <div className="center" style={{ pointerEvents: 'none' }}><p>{error || 'Loading the 3D view…'}</p></div>}
      {busy && !loading && <span className="win-tag"><span className="spin" />Updating…</span>}
      <div className="win-foot">
        {style === 'color' ? <span className="legend">Low<i />High</span> : <span />}
        <div className="hflex">
          <button type="button" className="win-btn" title={style === 'color' ? 'Show it in gold' : 'Show the height as colours'} onClick={() => setStyle(style === 'color' ? 'gold' : 'color')}>
            <span style={{ width: 11, height: 11, borderRadius: 99, background: style === 'color' ? '#c08a45' : 'var(--ramp)' }} />{style === 'color' ? 'Gold' : 'Colours'}
          </button>
          <button type="button" className="win-btn" title="Straight view again. Drag to turn, right-drag to move, scroll to zoom." aria-label="Reset the view" onClick={() => api.current?.home()}><Icon name="home" size={15} /></button>
          {children}
        </div>
      </div>
    </div>
  )
}
