import { useEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { Icon } from './icons'

// Large studio-lit 3D view of a relief plate. `url` is either the packed height PNG
// written by Clay mode (`relief3d.png`: R = high byte, G = low byte of the 16-bit height)
// or, for older results, a preview GLB. The mesh is rebuilt when `url` or `depthRatio`
// changes; the camera stays where the user left it, so live slider updates don't jump.

export type ViewStyle = 'color' | 'gold'
const STYLE_KEY = 'relief.viewStyle'

type Props = {
  url: string
  depthRatio: number        // relief depth ÷ plate width (both in mm)
  busy?: boolean
}

async function loadHeights(url: string): Promise<{ w: number; h: number; z: Float32Array }> {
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

// The relief surface only (no base slab or walls, like the STL): width 1, centred on the
// origin, facing +Z. The material is double-sided so the back is not see-through.
function surfaceGeometry(w: number, h: number, z: Float32Array, depth: number): THREE.BufferGeometry {
  const W = 1, H = (h - 1) / (w - 1)
  const pos = new Float32Array(w * h * 3)
  for (let i = 0; i < w * h; i++) {
    pos[i * 3] = (i % w) / (w - 1) * W - W / 2
    pos[i * 3 + 1] = H / 2 - Math.floor(i / w) / (h - 1) * H     // image row 0 at the top
    pos[i * 3 + 2] = z[i] * depth
  }
  const idx = new Uint32Array((w - 1) * (h - 1) * 6)
  let n = 0
  for (let y = 0; y < h - 1; y++) for (let x = 0; x < w - 1; x++) {
    const a = y * w + x, b = a + 1, c = a + w, d = c + 1
    idx[n++] = a; idx[n++] = c; idx[n++] = b
    idx[n++] = b; idx[n++] = c; idx[n++] = d
  }
  const g = new THREE.BufferGeometry()
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3))
  g.setIndex(new THREE.BufferAttribute(idx, 1))
  g.computeVertexNormals()
  g.setAttribute('color', new THREE.BufferAttribute(heightColors(w, h, z, g.getAttribute('normal').array as Float32Array), 3))
  return g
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

function heightColors(w: number, h: number, z: Float32Array, nrm: Float32Array): Float32Array {
  const out = new Float32Array(w * h * 3)
  const c = new THREE.Color(), bg = new THREE.Color()
  // colour by RANK among the subject's heights (not raw height), so the colours spread
  // over the subject whatever its height curve: lower half green, top third copper
  const BINS = 1024, hist = new Float32Array(BINS)
  let nSub = 0
  for (let i = 0; i < z.length; i++) if (z[i] > 0.02) { hist[Math.min(BINS - 1, Math.floor(z[i] * BINS))]++; nSub++ }
  const cdf = new Float32Array(BINS)
  for (let k = 0, acc = 0; k < BINS; k++) { acc += hist[k]; cdf[k] = nSub ? acc / nSub : k / BINS }
  for (let i = 0; i < w * h; i++) {
    const v = z[i] > 0.02 ? 0.05 + 0.95 * cdf[Math.min(BINS - 1, Math.floor(z[i] * BINS))] : z[i]
    let k = 1
    while (k < RAMP_C.length - 1 && v > RAMP_C[k][0]) k++
    const [t0, c0] = RAMP_C[k - 1], [t1, c1] = RAMP_C[k]
    c.copy(c0).lerp(c1, Math.min(1, Math.max(0, (v - t0) / (t1 - t0 || 1))))
    const u = (i % w) / (w - 1), r = Math.floor(i / w) / (h - 1)
    bg.copy(BG_DARK).lerp(BG_LIGHT, smooth(0.1, 1.3, u * 0.8 + (1 - r) * 0.7))
    c.lerp(bg, 1 - smooth(0.0, 0.03, z[i]))                 // the flat background
    const shade = 0.28 + 0.72 * smooth(0.18, 0.8, nrm[i * 3 + 2])   // steep walls -> dark outline
    out[i * 3] = c.r * shade; out[i * 3 + 1] = c.g * shade; out[i * 3 + 2] = c.b * shade
  }
  return out
}

export default function ReliefViewer({ url, depthRatio, busy }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const [style, setStyle] = useState<ViewStyle>(() => (localStorage.getItem(STYLE_KEY) as ViewStyle) || 'color')
  const styleRef = useRef(style)
  const api = useRef<{
    scene: THREE.Scene; camera: THREE.PerspectiveCamera; controls: OrbitControls
    mats: Record<ViewStyle, THREE.Material>; mesh: THREE.Object3D | null; plateH: number
    home: () => void; applyStyle: (s: ViewStyle) => void
  } | null>(null)
  const data = useRef<{ url: string; w: number; h: number; z: Float32Array } | null>(null)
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
    renderer.setPixelRatio(Math.min(2, window.devicePixelRatio))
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

    const mats: Record<ViewStyle, THREE.Material> = {
      gold: new THREE.MeshStandardMaterial({ color: 0xc08a45, metalness: 0.55, roughness: 0.36, side: THREE.DoubleSide }),
      color: new THREE.MeshPhongMaterial({ vertexColors: true, shininess: 60, specular: 0x6a6a6a, side: THREE.DoubleSide }),
    }
    const applyStyle = (s: ViewStyle) => {
      const color = s === 'color'
      renderer.toneMapping = color ? THREE.NoToneMapping : THREE.ACESFilmicToneMapping
      key.intensity = color ? 2.2 : 2.0
      rim.intensity = color ? 0.35 : 0.6
      hemi.intensity = color ? 0.9 : 0.25
      hemi.groundColor.set(color ? 0x3a4a4a : 0x1a1410)
      scene.environmentIntensity = color ? 0 : 0.6
      const m = api.current?.mesh
      m?.traverse((o) => { if ((o as THREE.Mesh).isMesh) (o as THREE.Mesh).material = mats[s] })
      Object.values(mats).forEach((x) => { x.needsUpdate = true })
    }
    api.current = { scene, camera, controls, mats, mesh: null, plateH: 1, home, applyStyle }
    applyStyle(styleRef.current)
    home()

    const size = () => {
      const w = el.clientWidth, h = el.clientHeight
      if (!w || !h) return
      renderer.setSize(w, h, false)
      renderer.domElement.style.width = '100%'; renderer.domElement.style.height = '100%'
      camera.aspect = w / h
      camera.updateProjectionMatrix()
    }
    const ro = new ResizeObserver(size)
    ro.observe(el); size()
    let raf = 0
    const loop = () => { controls.update(); renderer.render(scene, camera); raf = requestAnimationFrame(loop) }
    loop()
    return () => {
      cancelAnimationFrame(raf); ro.disconnect(); controls.dispose()
      const m = api.current?.mesh as THREE.Mesh | null
      m?.geometry?.dispose(); Object.values(mats).forEach((x) => x.dispose()); env.dispose(); pmrem.dispose(); renderer.dispose()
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
        a.mesh.traverse((o) => { if ((o as THREE.Mesh).isMesh) (o as THREE.Mesh).geometry.dispose() })
      }
      a.mesh = obj; a.scene.add(obj); a.plateH = plateH
      obj.traverse((o) => { if ((o as THREE.Mesh).isMesh) (o as THREE.Mesh).material = a.mats[styleRef.current] })
      if (first) a.home()                                // later live updates keep the camera
      setLoading(false); setError('')
    }
    const isGlb = /\.glb(\?|$)/i.test(url)
    if (isGlb) {
      new GLTFLoader().load(url, (gltf) => {
        if (!alive) return
        const root = gltf.scene
        const box = new THREE.Box3().setFromObject(root)
        const s = 1 / Math.max(1e-6, box.max.x - box.min.x)
        const c = box.getCenter(new THREE.Vector3())
        root.scale.setScalar(s)
        root.position.set(-c.x * s, -c.y * s, -box.max.z * s + depthRatio)
        swap(root, (box.max.y - box.min.y) * s)
      }, undefined, () => { if (alive) { setError('Could not load the 3D preview.'); setLoading(false) } })
      return () => { alive = false }
    }
    const build = (d: { w: number; h: number; z: Float32Array }) => {
      if (!alive) return
      swap(new THREE.Mesh(surfaceGeometry(d.w, d.h, d.z, depthRatio), a.mats[styleRef.current]), (d.h - 1) / (d.w - 1))
    }
    if (data.current && data.current.url === url) build(data.current)
    else {
      if (!a.mesh) setLoading(true)
      loadHeights(url).then((d) => { data.current = { url, ...d }; build(d) })
        .catch(() => { if (alive) { setError('Could not load the 3D preview.'); setLoading(false) } })
    }
    return () => { alive = false }
  }, [url, depthRatio])

  const btn: React.CSSProperties = { width: 34, height: 34, display: 'flex', alignItems: 'center', justifyContent: 'center', borderRadius: 10, border: '1px solid rgba(255,255,255,.14)', background: 'rgba(20,20,24,.55)', color: 'rgba(255,255,255,.85)', cursor: 'pointer', backdropFilter: 'blur(6px)' }
  const full = () => {
    const el = host.current?.parentElement
    if (!el) return
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {})
    else el.requestFullscreen().catch(() => {})
  }
  return (
    <div style={{ position: 'relative', width: '100%', height: '100%', borderRadius: 16, overflow: 'hidden',
      background: 'radial-gradient(120% 90% at 50% 35%, #3a3a40 0%, #1d1d22 55%, #0e0e11 100%)' }}>
      <div ref={host} style={{ position: 'absolute', inset: 0, cursor: 'grab' }} />
      {(loading || error) && (
        <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'rgba(255,255,255,.6)', font: '500 13px var(--hf-font-sans)', pointerEvents: 'none' }}>
          {error || 'Loading 3D view…'}
        </div>
      )}
      {busy && (
        <span style={{ position: 'absolute', top: 12, left: 12, display: 'inline-flex', alignItems: 'center', gap: 6, height: 26, padding: '0 11px', borderRadius: 99, background: 'rgba(20,20,24,.6)', color: 'rgba(255,255,255,.85)', font: '600 11px var(--hf-font-sans)', backdropFilter: 'blur(6px)' }}>
          <span style={{ width: 7, height: 7, borderRadius: 99, background: 'var(--hf-live)', animation: 'rs-pulse 1.6s var(--hf-ease-out) infinite' }} />Updating…
        </span>
      )}
      <div style={{ position: 'absolute', right: 12, bottom: 12, display: 'flex', gap: 8 }}>
        <button title={style === 'color' ? 'Switch to gold' : 'Switch to colour by height'} style={{ ...btn, width: 'auto', padding: '0 11px', gap: 7, font: '600 11.5px var(--hf-font-sans)' }}
          onClick={() => setStyle(style === 'color' ? 'gold' : 'color')}>
          <span style={{ width: 12, height: 12, borderRadius: 99, background: style === 'color' ? 'linear-gradient(135deg,#2f8f9f,#3f9f5e 55%,#cf8259)' : '#c08a45' }} />
          {style === 'color' ? 'Colour' : 'Gold'}
        </button>
        <button title="Reset view" style={btn} onClick={() => api.current?.home()}><Icon name="rerun" size={15} /></button>
        <button title="Full screen" style={btn} onClick={full}><Icon name="expand" size={15} /></button>
      </div>
      <span style={{ position: 'absolute', left: 14, bottom: 14, font: '400 11px var(--hf-font-sans)', color: 'rgba(255,255,255,.45)', pointerEvents: 'none' }}>
        Drag to rotate · right-drag to pan · scroll to zoom
      </span>
    </div>
  )
}
