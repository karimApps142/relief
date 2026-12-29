// Turntable for any GLB (picture to 3D model, 3D heat map). Loaded only when needed; works offline.
import { useEffect, useRef, useState } from 'react'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { Icon } from './icons'

export default function ModelViewer({ url, children }: { url: string; children?: React.ReactNode }) {
  const host = useRef<HTMLDivElement>(null), home = useRef(() => {})
  const [state, setState] = useState('Loading the 3D view…')
  useEffect(() => {
    const el = host.current!
    setState('Loading the 3D view…')
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
    renderer.setPixelRatio(Math.min(2, window.devicePixelRatio))
    renderer.toneMapping = THREE.ACESFilmicToneMapping
    renderer.domElement.style.cssText = 'display:block;width:100%;height:100%'
    el.appendChild(renderer.domElement)
    const scene = new THREE.Scene(), pmrem = new THREE.PMREMGenerator(renderer), env = pmrem.fromScene(new RoomEnvironment(), 0.04).texture
    scene.environment = env; scene.environmentIntensity = 0.75
    const light = new THREE.DirectionalLight(0xfff4e6, 1.7); light.position.set(-1.2, 1.5, 1.6); scene.add(light)
    const camera = new THREE.PerspectiveCamera(30, 1, 0.01, 50), controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true; controls.dampingFactor = 0.08; controls.minDistance = 0.4; controls.maxDistance = 8
    let dirty = true, alive = true, raf = 0, half = new THREE.Vector3(0.5, 0.5, 0.5)
    home.current = () => {                                    // a little from the side, everything in view
      const t = Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)), d = 1.15 * Math.max(half.y / t, half.x / (t * camera.aspect)) + half.z
      controls.target.set(0, 0, 0); camera.position.set(-0.3 * d, 0.16 * d, 0.94 * d); controls.update(); dirty = true
    }
    const ro = new ResizeObserver(() => {
      if (!el.clientWidth || !el.clientHeight) return
      renderer.setSize(el.clientWidth, el.clientHeight, false)
      camera.aspect = el.clientWidth / el.clientHeight; camera.updateProjectionMatrix(); dirty = true
    })
    ro.observe(el)
    let root: THREE.Object3D | null = null
    new GLTFLoader().load(url, (g) => {
      if (!alive) return
      root = g.scene
      const box = new THREE.Box3().setFromObject(root), size = box.getSize(new THREE.Vector3()), mid = box.getCenter(new THREE.Vector3())
      const k = 1 / Math.max(size.x, size.y, size.z, 1e-6)
      root.scale.setScalar(k); root.position.copy(mid).multiplyScalar(-k); half = size.multiplyScalar(k / 2)
      root.traverse((o) => { const m = (o as THREE.Mesh).material as THREE.Material | undefined; if (m) m.side = THREE.DoubleSide; const g = (o as THREE.Mesh).geometry; if (g && !g.getAttribute('normal')) { g.computeVertexNormals(); (m as THREE.MeshStandardMaterial).flatShading = false } })
      scene.add(root); home.current(); setState('')
    }, undefined, () => { if (alive) setState('The 3D view could not be loaded. The files below still work.') })
    const loop = () => { if (controls.update() || dirty) { dirty = false; renderer.render(scene, camera) } raf = requestAnimationFrame(loop) }
    loop()
    return () => {
      alive = false; cancelAnimationFrame(raf); ro.disconnect(); controls.dispose()
      root?.traverse((o) => {
        const m = o as THREE.Mesh
        if (!m.isMesh) return
        m.geometry.dispose()
        for (const x of [m.material].flat()) { (x as THREE.MeshStandardMaterial).map?.dispose(); x.dispose() }
      })
      env.dispose(); pmrem.dispose(); renderer.dispose(); renderer.domElement.remove()
    }
  }, [url])
  return (
    <div className="fill">
      <div ref={host} className="fill" style={{ cursor: 'grab' }} role="img" aria-label="3D view of the model" />
      {state && <div className="center" style={{ pointerEvents: 'none' }}><p>{state}</p></div>}
      <div className="win-foot"><span /><div className="hflex">
        <button type="button" className="win-btn" title="First view again. Drag to turn, right-drag to move, scroll to zoom." aria-label="Reset the view" onClick={() => home.current()}><Icon name="home" size={15} /></button>
        {children}
      </div></div>
    </div>
  )
}
