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

type Props = {
  url: string
  depthRatio: number        // relief depth ÷ plate width (both in mm)
  busy?: boolean
}

const BASE = 0.025           // plate thickness under the relief, as a fraction of its width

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

// Top surface grid + walls + bottom, plate width 1, centred on the origin, facing +Z.
function plateGeometry(w: number, h: number, z: Float32Array, depth: number): THREE.BufferGeometry {
  const W = 1, H = (h - 1) / (w - 1)
  const nTop = w * h
  const border: number[] = []                       // top-grid indices around the edge, in order
  for (let x = 0; x < w; x++) border.push(x)
  for (let y = 1; y < h; y++) border.push(y * w + w - 1)
  for (let x = w - 2; x >= 0; x--) border.push((h - 1) * w + x)
  for (let y = h - 2; y > 0; y--) border.push(y * w)
  const nB = border.length
  const pos = new Float32Array((nTop + nB * 2 + 4) * 3)
  const vx = (i: number) => (i % w) / (w - 1) * W - W / 2
  const vy = (i: number) => H / 2 - Math.floor(i / w) / (h - 1) * H    // image row 0 at the top
  for (let i = 0; i < nTop; i++) {
    pos[i * 3] = vx(i); pos[i * 3 + 1] = vy(i); pos[i * 3 + 2] = z[i] * depth
  }
  // walls: a copy of the edge at the surface height (sharp crease) and one at the bottom
  for (let k = 0; k < nB; k++) {
    const i = border[k], a = (nTop + k) * 3, b = (nTop + nB + k) * 3
    pos[a] = pos[b] = vx(i); pos[a + 1] = pos[b + 1] = vy(i)
    pos[a + 2] = z[i] * depth; pos[b + 2] = -BASE
  }
  const c0 = nTop + nB * 2                           // bottom face corners
  const corners = [[-W / 2, H / 2], [W / 2, H / 2], [W / 2, -H / 2], [-W / 2, -H / 2]]
  corners.forEach(([x, y], k) => { pos[(c0 + k) * 3] = x; pos[(c0 + k) * 3 + 1] = y; pos[(c0 + k) * 3 + 2] = -BASE })

  const idx = new Uint32Array((w - 1) * (h - 1) * 6 + nB * 6 + 6)
  let n = 0
  for (let y = 0; y < h - 1; y++) for (let x = 0; x < w - 1; x++) {
    const a = y * w + x, b = a + 1, c = a + w, d = c + 1
    idx[n++] = a; idx[n++] = c; idx[n++] = b
    idx[n++] = b; idx[n++] = c; idx[n++] = d
  }
  for (let k = 0; k < nB; k++) {                     // border runs clockwise seen from +Z
    const t0 = nTop + k, t1 = nTop + (k + 1) % nB, b0 = t0 + nB, b1 = t1 + nB
    idx[n++] = t0; idx[n++] = t1; idx[n++] = b0
    idx[n++] = t1; idx[n++] = b1; idx[n++] = b0
  }
  idx[n++] = c0; idx[n++] = c0 + 1; idx[n++] = c0 + 2
  idx[n++] = c0; idx[n++] = c0 + 2; idx[n++] = c0 + 3
  const g = new THREE.BufferGeometry()
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3))
  g.setIndex(new THREE.BufferAttribute(idx, 1))
  g.computeVertexNormals()
  return g
}

export default function ReliefViewer({ url, depthRatio, busy }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const api = useRef<{
    scene: THREE.Scene; camera: THREE.PerspectiveCamera; controls: OrbitControls
    mat: THREE.MeshStandardMaterial; mesh: THREE.Object3D | null; home: () => void
  } | null>(null)
  const data = useRef<{ url: string; w: number; h: number; z: Float32Array } | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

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
    const key = new THREE.DirectionalLight(0xfff1e0, 2.0)   // raking light from the upper left
    key.position.set(-1.2, 1.4, 1.1)
    const rim = new THREE.DirectionalLight(0xbfd4ff, 0.6)
    rim.position.set(1.3, -0.6, 0.8)
    scene.add(key, rim, new THREE.HemisphereLight(0xfff1dc, 0x1a1410, 0.25))

    const camera = new THREE.PerspectiveCamera(30, 1, 0.01, 50)
    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.08
    controls.minDistance = 0.35
    controls.maxDistance = 6
    const home = () => {                                 // plate seen slightly from below, in perspective
      controls.target.set(0, 0, 0)
      camera.position.set(0.34, -0.95, 2.45)
      camera.up.set(0, 1, 0)
      controls.update()
    }
    home()

    const mat = new THREE.MeshStandardMaterial({ color: 0xc08a45, metalness: 0.55, roughness: 0.36 })
    api.current = { scene, camera, controls, mat, mesh: null, home }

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
      m?.geometry?.dispose(); mat.dispose(); env.dispose(); pmrem.dispose(); renderer.dispose()
      el.removeChild(renderer.domElement)
      api.current = null
    }
  }, [])

  // mesh: on each new height texture (or depth change)
  useEffect(() => {
    let alive = true
    const a = api.current
    if (!a || !url) return
    const swap = (obj: THREE.Object3D) => {
      if (a.mesh) {
        a.scene.remove(a.mesh)
        a.mesh.traverse((o) => { if ((o as THREE.Mesh).isMesh) (o as THREE.Mesh).geometry.dispose() })
      }
      a.mesh = obj; a.scene.add(obj)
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
        root.traverse((o) => { if ((o as THREE.Mesh).isMesh) (o as THREE.Mesh).material = a.mat })
        swap(root)
      }, undefined, () => { if (alive) { setError('Could not load the 3D preview.'); setLoading(false) } })
      return () => { alive = false }
    }
    const build = (d: { w: number; h: number; z: Float32Array }) => {
      if (!alive) return
      swap(new THREE.Mesh(plateGeometry(d.w, d.h, d.z, depthRatio), a.mat))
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
        <button title="Reset view" style={btn} onClick={() => api.current?.home()}><Icon name="rerun" size={15} /></button>
        <button title="Full screen" style={btn} onClick={full}><Icon name="expand" size={15} /></button>
      </div>
      <span style={{ position: 'absolute', left: 14, bottom: 14, font: '400 11px var(--hf-font-sans)', color: 'rgba(255,255,255,.45)', pointerEvents: 'none' }}>
        Drag to rotate · right-drag to pan · scroll to zoom
      </span>
    </div>
  )
}
