# GDS → Omniverse Conversion

GDSII to USD conversion tools for visualizing SKY130 IC layouts in Omniverse USD Composer with RTX path-tracing.

![GDS Omniverse example](gds-ov-example.png)

## What's in this repo

| Path | Purpose |
|------|---------|
| `scripts/export_gds_usd.py` | Standalone CLI: convert GDSII cells → `.usda` files |
| `scripts/sky130_common.py` | SKY130 layer stack and dataset definitions |
| `exts/falcon.gds.viewer/` | Omniverse Kit 109 extension with live GDS loading panel |

Both tools produce Z-up USD stages with `metersPerUnit = 1e-6` (1 unit = 1 µm) and dual-shader materials — `UsdPreviewSurface` for Storm/Hydra and `OmniPBR` for RTX path-tracing.

---

## Quick Start

### 1. Create a virtual environment

```bash
python3 -m venv venv
venv/bin/pip install gdstk mapbox-earcut numpy usd-core
```

Windows:
```bat
python -m venv venv
venv\Scripts\pip install gdstk mapbox-earcut numpy usd-core
```

### 2. Provide a GDS file

Place your SKY130 GDSII file at `data/design.gds` (relative to this repo root), or pass `--gds` to override the path.

### 3. Export to USD

Export one cell:
```bash
venv/bin/python scripts/export_gds_usd.py --slug bandgap --outdir output/usd
```

Export all five SKY130 demo cells:
```bash
venv/bin/python scripts/export_gds_usd.py
```

Windows equivalents:
```bat
venv\Scripts\python scripts\export_gds_usd.py --slug bandgap --outdir output/usd
venv\Scripts\python scripts\export_gds_usd.py
```

Generated files are written under `output/usd/` as human-readable `.usda` files. Open them in any USD-aware tool:
```
File > Open  →  output/usd/bandgap.usda
```

Available slugs: `bandgap`, `regulator`, `bias`, `sar-comparator`, `sar-dac`

---

## Kit 109 Extension

The `exts/falcon.gds.viewer/` extension adds a panel to Omniverse USD Composer for live GDS loading without leaving the application.

### One-time setup — install deps into Kit's Python

```bash
# Kit App Template 109.x ships Python 3.12:
/path/to/kit-app-template/_build/linux-x86_64/release/kit/python/bin/python3 \
    -m pip install gdstk mapbox-earcut numpy
```

Windows:
```bat
_build\windows-x86_64\release\kit\python\python.exe -m pip install gdstk mapbox-earcut numpy
```

### Launch USD Composer with the extension

```bash
/path/to/kit-app-template/_build/linux-x86_64/release/my_company.my_usd_composer.kit.sh \
    --ext-folder /path/to/gds-ov-conversion/exts \
    --enable falcon.gds.viewer
```

> **Important:** `--ext-folder` must point to the `exts/` folder (the folder that *contains* `falcon.gds.viewer/`), not the extension directory itself.

### Or enable via the Extension Manager UI

1. Open **Window > Extensions**
2. Click the **gear icon (⚙)** → **Add extension search path**
3. Enter the full path to `exts/` and confirm
4. Search for **`falcon.gds.viewer`** and enable it

### Using the panel

1. Select a **Dataset** (Bandgap Reference, LDO Regulator, Bias Generator, SAR Comparator, SAR Capacitive DAC)
2. Set the **GDS File** path to your `design.gds`
3. Set the **Output Directory** where the `.usda` file will be saved
4. Click **Export to USD** — the GDS is processed in a background thread
5. Click **Open Stage** to replace the current stage, or **Reference into Stage** to add it as a sublayer
6. Use **Layer Visibility** checkboxes to show/hide individual process layers
7. Click **Fly Mode** then press `F` in the viewport to activate fly navigation

RTX rendering is enabled automatically on extension startup.

---

## USD Output Format

Each `.usda` file contains:

- Stage up-axis `Z`, `metersPerUnit = 1e-6` (1 unit = 1 µm)
- Hierarchy: `/World/GDS_{slug}/{LayerName}/Mesh`
- Each layer under its own `Xform` prim for visibility toggling
- Dual-shader materials — `UsdPreviewSurface` (Storm/Hydra) + `OmniPBR` MDL (RTX)
- Triangle-soup meshes with `faceVarying` normals and `doubleSided = true`

### SKY130 Layer Stack

| Layer | Name | Z bottom (µm) | Z top (µm) |
|-------|------|--------------|-----------|
| (64,20) | N-Well    | −1.00 | 0.00 |
| (65,20) | Diffusion | −0.12 | 0.01 |
| (66,20) | Poly      |  0.00 | 0.18 |
| (66,44) | LiCon     |  0.18 | 0.54 |
| (67,20) | LI        |  0.54 | 0.64 |
| (67,44) | MCon      |  0.64 | 0.97 |
| (68,20) | Metal 1   |  0.97 | 1.33 |
| (68,44) | Via 1     |  1.33 | 1.68 |
| (69,20) | Metal 2   |  1.68 | 2.04 |
| (69,44) | Via 2     |  2.04 | 2.39 |
| (70,20) | Metal 3   |  2.39 | 3.24 |
| (70,44) | Via 3     |  3.24 | 3.59 |
| (71,20) | Metal 4   |  3.59 | 4.44 |
| (71,44) | Via 4     |  4.44 | 4.79 |
| (72,20) | Metal 5   |  4.79 | 6.07 |

---

## Credits

SKY130 reference layouts from Christoph Weiser's `sky130_cw_ip`.
