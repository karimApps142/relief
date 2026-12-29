"""
features/: the tools of the program. One job, one tool, one model.

To add a feature:
  1. create features/<name>.py with a `Feature` subclass,
  2. import + register() it below.
The API (server.py) and UI enumerate REGISTRY automatically. Before adding one, check that no tool here
already does the job: a new way belongs into the existing tool, and replaces the old way if it is better.
"""
from .relief import ReliefFeature
from .mesh_relief import MeshReliefFeature
from .cutout import CutoutFeature
from .face_restore import FaceRestoreFeature
from .upscale import UpscaleFeature
from .image_edit import ImageEditFeature
from .text2img import Text2ImgFeature
from .image_to_3d import ImageTo3DFeature
from .image_to_svg import ImageToSVGFeature
from .room_mockup import RoomMockupFeature
from .apply_texture import ApplyTextureFeature
from .text_to_speech import TextToSpeechFeature

REGISTRY = {}


def register(feature):
    REGISTRY[feature.id] = feature


register(ReliefFeature())            # picture → relief: our own network, or Depthue Relief 2 for photos
register(MeshReliefFeature())        # 3D model → relief (pure geometry, no AI model)
register(CutoutFeature())            # background removal (BiRefNet)
register(FaceRestoreFeature())       # faces (GFPGAN via spandrel + facexlib)
register(UpscaleFeature())           # enlarge: 4x-UltraSharp, or with added detail (SD1.5 + Tile ControlNet)
register(ImageEditFeature())         # edit by instruction (Qwen-Image-Edit-2511)
register(Text2ImgFeature())          # new picture from words (Krea-2-Turbo)
register(ImageTo3DFeature())         # picture → 3D model (Hunyuan3D)
register(ImageToSVGFeature())        # logo or line art → SVG (Unlimited-SVG, isolated venv subprocess)
register(RoomMockupFeature())        # a CNC design in a room photo (Qwen-Image-Edit, two pictures)
register(ApplyTextureFeature())      # a material on an object (Qwen-Image-Edit, two pictures)
register(TextToSpeechFeature())      # speech (Qwen3-TTS; Hindi and Urdu: MMS)
