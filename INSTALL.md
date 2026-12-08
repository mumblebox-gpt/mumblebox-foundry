# Install Mumblebox 3D Asset Foundry

For an isolated installation managed by Pinokio, use [the Pinokio instructions](docs/PINOKIO.md). The steps below are for adding Foundry to an existing ComfyUI installation.

This preview runs locally on Windows with an NVIDIA GPU. It uses three Python environments: the existing ComfyUI host, an isolated texture/finishing worker, and a local Hi3D workbench. Keep their PyTorch installations separate. All example paths below are examples, not required machine paths.

Use a local directory outside OneDrive. Install Git, [uv](https://docs.astral.sh/uv/getting-started/installation/) (available on PATH), Python 3.13, Python 3.10, a current NVIDIA driver, and Blender 5.2.2 LTS. The validated system has 16 GB VRAM and 64 GB RAM; lower-memory machines are not yet qualified.

## 1. ComfyUI

Use a recent ComfyUI with native Qwen Image 2.1 and Pixal3D multiview support. The reference core revision is `483dae4326356b81de05d27aca3f433dd323cc25` (core 0.42.5), with frontend `1.59.0.dev2`. An older installation missing these nodes must be updated before loading the workflow. Comfy Desktop and a separately installed ComfyUI both work with the node package; use the actual core directory containing `folder_paths.py` and `custom_nodes`.

Extract this release into a separate folder, for example `C:\Tools\foundry-release`. Install the lightweight host dependencies using **ComfyUI's own Python**:

```powershell
& 'C:\Tools\ComfyUI\.venv\Scripts\python.exe' -m pip install -r 'C:\Tools\foundry-release\comfyui_asset_workshop\requirements.txt'
```

Do not install a second copy of old Foundry/Hi3D wrappers that register the same node names. This package owns its Hi3D bridge and finishing nodes. Native Qwen nodes are supplied by ComfyUI; QwenUnionT8 is not required.

## 2. Isolated texture and finishing worker

Clone the tested TRELLIS.2 wrapper and create a separate Python 3.13 environment:

```powershell
git clone https://github.com/visualbruno/ComfyUI-Trellis2.git C:\Tools\foundry-trellis
git -C C:\Tools\foundry-trellis checkout b0e84c0f29857a444e8bcb5b9be2ea218e96efd0
py -3.13 -m venv C:\Tools\foundry-worker
& 'C:\Tools\foundry-worker\Scripts\python.exe' -m pip install --upgrade pip
& 'C:\Tools\foundry-worker\Scripts\python.exe' -m pip install torch==2.10.0+cu130 torchvision==0.25.0+cu130 --index-url https://download.pytorch.org/whl/cu130
& 'C:\Tools\foundry-worker\Scripts\python.exe' -m pip install -r 'C:\Tools\foundry-release\requirements-worker-windows.txt'
```

Install the five **cp313 / win_amd64** wheels from the checked-out wrapper's `wheels/Windows/Torch2100/CUDA 13.1` directory: cumesh, flex_gemm, nvdiffrast, nvdiffrec_render and o_voxel. Use that directory's exact wheel filenames:

```powershell
$wheelFolder = 'C:\Tools\foundry-trellis\wheels\Windows\Torch2100\CUDA 13.1'
foreach ($package in @('cumesh','flex_gemm','nvdiffrast','nvdiffrec_render','o_voxel')) {
    $wheel = @(Get-ChildItem -LiteralPath $wheelFolder -Filter "$package-*-cp313-cp313-win_amd64.whl")
    if ($wheel.Count -ne 1) { throw "Expected one matching wheel for $package" }
    & 'C:\Tools\foundry-worker\Scripts\python.exe' -m pip install $wheel[0].FullName
    if ($LASTEXITCODE -ne 0) { throw 'Worker wheel installation failed' }
}
New-Item -ItemType Directory -Force C:\Tools\foundry-texture-models
```

The wrapper source is used by the isolated worker; do not install it as another active ComfyUI custom-node pack. No model weights need to be downloaded at this point. The texture stage obtains its pinned snapshots on first use. The default DINOv3 acquisition uses the documented public distribution with checksum verification; it does not depend on Meta's Hugging Face approval queue. Alternate resources can have separate access requirements.

## Hi3D maintenance in Preview 37

New Single Image or Text runs use 1024 refinement. Saved choices, including 1536, remain unchanged; select 1024 explicitly when you want that setting on an existing run. CPU offload still uses system RAM while computing on CUDA.

Pinokio Install and Repair verify and apply the pinned Hi3D pass-buffer correction. An independently managed external Hi3D service is not modified automatically. Startup pressure checks catch already-critical RAM, Windows commit and VRAM conditions; they do not establish the peak requirement of a selected asset or qualify every 20 GB GPU workload.

## 3. Hi3D workbench

This preview integrates the local [T8 Hi3D workbench](https://github.com/T8mars/Comfyui-Hi3d-T8). It provides the service used by Foundry's bridge. Setup installs code/dependencies, not models unless explicitly requested.

```powershell
git clone https://github.com/T8mars/Comfyui-Hi3d-T8.git C:\Tools\foundry-hi3d
git -C C:\Tools\foundry-hi3d checkout dd5776d720974ca7a4b7a185415be4259da5a50d
& 'C:\Tools\foundry-hi3d\scripts\Setup.ps1' -Python 'C:\Path\To\Python310\python.exe'
```

**Omit `-DownloadModels`.** Foundry requests the workbench's pinned model download when refinement is first used. Start the service before running refinement:

```powershell
Set-Location C:\Tools\foundry-hi3d
& '.\.venv\Scripts\python.exe' -m hi3d_workbench --port 8378
```

Keep it running. It listens on the local computer. The pinned workbench has no model-download cancel endpoint: cancelling a Foundry job prevents refinement submission but an already-started Hi3D model download continues in that service. Completed model files are reused.

## 4. Install Foundry and configure paths

Run the release installer with your actual paths:

```powershell
py -3.13 C:\Tools\foundry-release\scripts\install_foundry.py `
  --comfy C:\Tools\ComfyUI `
  --worker-python C:\Tools\foundry-worker\Scripts\python.exe `
  --trellis-repo C:\Tools\foundry-trellis `
  --trellis-models C:\Tools\foundry-texture-models `
  --blender 'C:\Program Files\Blender Foundation\Blender 5.2\blender.exe'
```

If ComfyUI uses a custom `--user-directory`, pass the same directory to this installer. If its interpreter is not at `<core>/.venv/Scripts/python.exe`, also pass `--host-python` with ComfyUI's actual Python executable. The installer copies the node package, installs and probes the pinned HairDeck software in the host, and writes private paths to `user/asset-workshop.json`. Existing settings and changed installation files are backed up under `user/mumblebox-foundry/install-backups`. It does not remove models, user outputs or other custom nodes.

HairDeck weights download when its workflow is first run. Its separate Blender 4.2/VRM export tools download on first use of rigged output or motion; they do not replace Blender 5.2. See [HairDeck workflow and limitations](docs/HAIR-WORKFLOW.md).

Restart ComfyUI, then open:

`custom_nodes/comfyui_asset_workshop/workflows/Mumblebox 3D Asset Foundry.json`

The interface appears in the same graph as the pipeline. Expand **Create a Mesh from an Image** and choose **Turnaround**, **3D-Guided** or **Splat & Solid**. Each method has its own wizard and processing branch. The graph has empty input fields; no sample assets or saved production sessions are bundled.

3D-Guided uses Blender for measured views and requires the pinned core's native `LoadMoGeModel`, `MoGeInference`, `TextEncodeQwenImage21` and `ZImageFunControlnet` nodes. The Pinokio installer probes the MoGe model import and render-adapter dependencies. The method uses the same configured Blender, worker and Hi3D service as the existing workflow; no Blender MCP add-on or separate experimental repository is required.

Splat & Solid requires the pinned core's native Idol/TripoSplat, Gaussian splat and mesh-processing modules. The existing finishing worker owns its NumPy/trimesh/PyMeshLab audit. The installer probes these actual entry points. Pass `--hi3d-models` with an external Hi3D weights directory to include it in Settings model management; Pinokio registers its own location automatically. See [Splat & Solid](docs/SPLAT-SOLID.md).

## 5. First use and updates

Required resources for the selected workflow are prepared before generation. The interface shows first-use messages and transfer progress. Native models are stored in ComfyUI's model directories; isolated texture snapshots use the configured texture-model directory; Hi3D owns its own model directory. Models are loaded and released by stage. Model weights are downloaded from upstream providers, not from this project's GitHub archive or another user's PC.

Enter a Hugging Face token in Settings for gated resources. For Civitai downloads, the browser's API-key help links to the account settings and explains where to paste the key. Downloaded Civitai resources are for initial image creation only.

Foundry checks its GitHub Releases feed if automatic checking is enabled. **Check for updates** is also in Settings. Download a new release from GitHub and rerun the installer while ComfyUI is stopped. The checker does not execute downloaded code or overwrite a workflow.

For an update rollback, stop ComfyUI and restore the changed files/config listed in the corresponding install-backup directory. Keep your input/output/model directories.

## Troubleshooting

- **Missing native nodes:** compare your ComfyUI revision with dependencies.json; update ComfyUI rather than installing unrelated nodes.
- **Missing Interface:** verify this package loaded without import errors, then reload the ComfyUI frontend after restart.
- **Hi3D unavailable:** start its local service and check http://127.0.0.1:8378 before retrying.
- **Texture worker import failure:** check the isolated Python version, PyTorch build and matching cp313 wheels. Do not replace the host's PyTorch.
- **Model hash mismatch:** Foundry preserves the existing file and reports it. Resolve that specific file; do not delete the whole model directory.
- **Out of memory:** retry with lower detail/export choices. Only Default is configured; other memory profiles are not active yet.


For the CCORE prop workflow, the Foundry installer installs the pinned Playwright package into the ComfyUI host environment and prepares its Chromium headless shell. If installing the custom node manually, run the extension’s host requirements and then run `python -m playwright install chromium --only-shell` with the same host interpreter. CCORE model weights are downloaded on first use.


## Orbit to Mesh, Orbit with Splats and Virtual Turntable dependencies

These workflows use the native ComfyUI P-H3 Image and MiniMax H3 nodes, BiRefNet,
and the H3 attention and feed-forward memory controls from
[ComfyUI-KJNodes](https://github.com/kijai/ComfyUI-KJNodes). The model-credit panel
links to the original weights and to MiniMax’s license application. Install
the matching licensed model files in the folders declared by their authors.
The wizards report missing nodes and model files before generation. Pinokio installs the
pinned ComfyUI and KJNodes software for these workflows. For a standalone install,
use the ComfyUI and KJNodes revisions in `dependencies.json` and install the
declared KJNodes packages into the ComfyUI host environment.

Orbit to Mesh and Orbit with Splats use COLMAP for camera alignment. Orbit with
Splats downloads the pinned [Brush 0.3.0 Windows archive](https://github.com/ArthurBrussee/brush/releases/tag/v0.3.0)
automatically when you first train a splat. Foundry verifies the archive and its executable
before installing it in the Foundry tools folder. If the download stops, retry the workflow
from its saved stages. An administrator can set `MUMBLEBOX_BRUSH` to an existing verified
build before launching ComfyUI. For the hybrid MP4 export, install the
host requirements, including `imageio-ffmpeg`, in your ComfyUI Python environment.
Pinokio installs the host requirements automatically.

 Virtual Turntable also needs the
tools for its selected photogrammetry engine.

Install the photogrammetry engine you want to use. The tested Windows builds are
[Meshroom 2025.1.0](https://github.com/alicevision/Meshroom/releases/tag/v2025.1.0)
with AliceVision 3.3.0, or
[COLMAP 4.2.1](https://github.com/colmap/colmap/releases/tag/4.2.1) with
[OpenMVS 2.4.0 CUDA](https://github.com/cdcseacave/openMVS/releases/tag/v2.4.0)
and the separate CPU TextureMesh build from
[OpenMVS revision 14ad2571](https://github.com/cdcseacave/openMVS/tree/14ad2571aac650bfabf54296d31aabed7a19fdde).
That texture build contains the upstream fix for dark seams. Keep each
executable next to the libraries shipped with its own build.

Foundry checks versioned subdirectories under the system drive’s Tools directory.
To use a different Tools folder, set MUMBLEBOX_PHOTOGRAMMETRY_TOOLS before
launching ComfyUI. To use individual paths, set
MUMBLEBOX_PHOTOGRAMMETRY_CONFIG to an absolute JSON file containing any of
meshroom_batch, colmap, openmvs (the CUDA binaries’ directory), and
openmvs_texture. Use absolute paths inside the JSON. The wizard lists missing
executables on its engine-selection page.
