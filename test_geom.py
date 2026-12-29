"""test_geom.py: relief_core, heights to files. CPU, no models.
Run: python test_geom.py"""
import cv2
import numpy as np
import trimesh

import relief_core as rc

# a smooth dome on a flat plate
H = W = 256
yy, xx = np.mgrid[0:H, 0:W].astype(np.float64)
r2 = ((xx - W / 2) ** 2 + (yy - H / 2) ** 2) / 90 ** 2
dome, mask = np.sqrt(np.clip(1 - r2, 0, 1)), (r2 <= 1).astype(np.float32)

# 1. 16-bit height map, closed solid, open surface
h16 = rc.to_heightmap_16bit(dome)
cv2.imwrite("test_relief.png", h16)
solid, surface = rc.heightmap_to_solid(h16, 8.0, 0.1), rc.heightmap_to_surface(h16, 8.0, 0.1)
solid.export("test_relief.stl")
assert h16.dtype == np.uint16 and h16.max() > 65000 and h16[0, 0] == 0
assert solid.is_watertight and not surface.is_watertight
assert abs(np.ptp(surface.vertices[:, 2]) - 8.0) < 0.01 and abs(np.ptp(surface.vertices[:, 0]) - 25.5) < 1e-6
print("1 files ok")

# 2. STL and preview stand upright: image top = largest Y, faces up = +Z
tall = np.zeros((40, 30), np.uint16)
tall[:10] = 60000
for build in (rc.heightmap_to_surface, rc.heightmap_to_solid, rc.heightmap_to_preview):
    V = np.asarray(build(tall, 8.0, 1.0).vertices)
    assert V[V[:, 2] > V[:, 2].max() - 0.01][:, 1].mean() > V[:, 1].mean(), f"{build.__name__}: image top is not at max Y"
flat = rc.heightmap_to_surface(np.full((5, 5), 30000, np.uint16), 8.0, 1.0)
assert np.all(np.asarray(flat.face_normals)[:, 2] > 0.99), "surface normals must face +Z"
print("2 orientation ok")

# 3. a 3D model becomes heights: its near side is high, the empty part is the plate
ball = trimesh.creation.icosphere(subdivisions=4)
ball.apply_translation([5, 5, 5])
depth, seen = rc.mesh_to_heightmap(ball, "front", 200)
assert depth.shape == seen.shape == (200, 200) and seen[0, 0] == 0 and seen[100, 100] == 1
h = rc.seat_on_plate(depth, seen)
assert h.dtype == np.float32 and h[0, 0] == 0 and abs(h.max() - 0.95) < 1e-6 and h[seen > 0].min() >= 0.5
assert h[100, 100] > h[100, 20] > 0.5 and rc.seat_on_plate(depth, seen, bg=0.5)[0, 0] == 0.5
turned = rc.seat_on_plate(depth, seen, invert=True)
assert turned[100, 100] < turned[100, 20]
assert rc.seat_on_plate(depth, seen * 0).max() == 0
print("3 model to heights ok")
print("ALL GEOMETRY TESTS PASSED")
