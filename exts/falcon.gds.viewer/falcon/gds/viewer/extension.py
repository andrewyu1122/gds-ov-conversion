"""Falcon GDS Viewer — Kit 109 extension.

Loads SKY130 GDSII layouts as USD into Omniverse USD Composer with:
  • Layer visibility panel
  • RTX rendering toggle
  • Fly-mode shortcut hint
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

# ── optional heavy deps (graceful degradation if missing) ────────────────────
try:
    import gdstk
    import mapbox_earcut as earcut
    import numpy as np
    _DEPS_OK = True
    _DEPS_ERROR = ""
except ImportError as _exc:
    _DEPS_OK = False
    _DEPS_ERROR = str(_exc)

# ── Omniverse / Kit imports ───────────────────────────────────────────────────
import omni.ext
import omni.kit.app
import omni.ui as ui
import omni.usd
import carb

try:
    import omni.kit.viewport.utility as vp_util
    _VP_UTIL_OK = True
except ImportError:
    _VP_UTIL_OK = False

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

# ─────────────────────────────────────────────────────────────────────────────
# Inlined layer stack (Kit python cannot import from scripts/)
# ─────────────────────────────────────────────────────────────────────────────

LAYER_STACK: dict[tuple[int, int], dict] = {
    (64, 20): {"name": "N-Well",   "color": "#ba9776", "opacity": 0.24, "z_bottom": -1.00, "z_top": 0.00},
    (65, 20): {"name": "Diffusion","color": "#43c96b", "opacity": 0.72, "z_bottom": -0.12, "z_top": 0.01},
    (66, 20): {"name": "Poly",     "color": "#ef5d4c", "opacity": 0.84, "z_bottom":  0.00, "z_top": 0.18},
    (66, 44): {"name": "LiCon",    "color": "#9c9da2", "opacity": 0.93, "z_bottom":  0.18, "z_top": 0.54},
    (67, 20): {"name": "LI",       "color": "#8556af", "opacity": 0.82, "z_bottom":  0.54, "z_top": 0.64},
    (67, 44): {"name": "MCon",     "color": "#9c9da2", "opacity": 0.93, "z_bottom":  0.64, "z_top": 0.97},
    (68, 20): {"name": "Metal 1",  "color": "#4d7ced", "opacity": 0.82, "z_bottom":  0.97, "z_top": 1.33},
    (68, 44): {"name": "Via 1",    "color": "#a6a8ad", "opacity": 0.94, "z_bottom":  1.33, "z_top": 1.68},
    (69, 20): {"name": "Metal 2",  "color": "#4ab6d9", "opacity": 0.82, "z_bottom":  1.68, "z_top": 2.04},
    (69, 44): {"name": "Via 2",    "color": "#a6a8ad", "opacity": 0.94, "z_bottom":  2.04, "z_top": 2.39},
    (70, 20): {"name": "Metal 3",  "color": "#f0a13b", "opacity": 0.84, "z_bottom":  2.39, "z_top": 3.24},
    (70, 44): {"name": "Via 3",    "color": "#a6a8ad", "opacity": 0.94, "z_bottom":  3.24, "z_top": 3.59},
    (71, 20): {"name": "Metal 4",  "color": "#cf6ca7", "opacity": 0.84, "z_bottom":  3.59, "z_top": 4.44},
    (71, 44): {"name": "Via 4",    "color": "#a6a8ad", "opacity": 0.94, "z_bottom":  4.44, "z_top": 4.79},
    (72, 20): {"name": "Metal 5",  "color": "#d9c24a", "opacity": 0.84, "z_bottom":  4.79, "z_top": 6.07},
}

DETAIL_DATASETS = [
    {"slug": "bandgap",        "cell": "bandgap",         "title": "Bandgap Reference"},
    {"slug": "regulator",      "cell": "regulator",       "title": "LDO Regulator"},
    {"slug": "bias",           "cell": "bias",            "title": "Bias Generator"},
    {"slug": "sar-comparator", "cell": "sar__comparator", "title": "SAR Comparator"},
    {"slug": "sar-dac",        "cell": "sar__dac",        "title": "SAR Capacitive DAC"},
]

# ─────────────────────────────────────────────────────────────────────────────
# Geometry helpers (inlined from export_gds_glb.py, prefixed _)
# ─────────────────────────────────────────────────────────────────────────────

_SAFE_RE = re.compile(r"[^A-Za-z0-9_]")


def _safe_name(name: str) -> str:
    return _SAFE_RE.sub("_", name)


def _sanitize_vertices(points: "np.ndarray") -> "np.ndarray":
    if len(points) < 3:
        return np.empty((0, 2), dtype=np.float64)
    if np.allclose(points[0], points[-1]):
        points = points[:-1]
    deduped = [points[0]]
    for point in points[1:]:
        if not np.allclose(point, deduped[-1]):
            deduped.append(point)
    if len(deduped) >= 3 and np.allclose(deduped[0], deduped[-1]):
        deduped.pop()
    if len(deduped) < 3:
        return np.empty((0, 2), dtype=np.float64)
    return np.asarray(deduped, dtype=np.float64)


def _append_triangle(
    positions: list,
    normals: list,
    a: "np.ndarray",
    b: "np.ndarray",
    c: "np.ndarray",
    expected_normal: "np.ndarray | None" = None,
    outward_hint: "np.ndarray | None" = None,
) -> None:
    normal = np.cross(b - a, c - a)
    length = np.linalg.norm(normal)
    if length < 1e-9:
        return
    normal = normal / length
    if expected_normal is not None and np.dot(normal, expected_normal) < 0:
        b, c = c, b
        normal = -normal
    elif outward_hint is not None and np.dot(normal, outward_hint) < 0:
        b, c = c, b
        normal = -normal
    positions.extend((a, b, c))
    normals.extend((normal, normal, normal))


def _build_polygon_mesh(
    points: "np.ndarray",
    z_bottom: float,
    z_top: float,
    center_x: float,
    center_y: float,
) -> tuple[list, list]:
    points = _sanitize_vertices(points)
    if len(points) < 3:
        return [], []

    UP = np.array([0.0, 0.0, 1.0], dtype=np.float32)
    DOWN = np.array([0.0, 0.0, -1.0], dtype=np.float32)

    positions: list = []
    normals: list = []
    ring_end_indices = np.array([len(points)], dtype=np.uint32)
    triangles = earcut.triangulate_float64(points, ring_end_indices).reshape(-1, 3)

    def lift(p: "np.ndarray", h: float) -> "np.ndarray":
        return np.array([p[0] - center_x, p[1] - center_y, h], dtype=np.float32)

    top_verts = np.array([lift(p, z_top) for p in points], dtype=np.float32)
    bot_verts = np.array([lift(p, z_bottom) for p in points], dtype=np.float32)
    poly_center = np.array(
        [points[:, 0].mean() - center_x, points[:, 1].mean() - center_y, (z_bottom + z_top) * 0.5],
        dtype=np.float32,
    )

    for i0, i1, i2 in triangles:
        _append_triangle(positions, normals, top_verts[i0], top_verts[i1], top_verts[i2], expected_normal=UP)
        _append_triangle(positions, normals, bot_verts[i0], bot_verts[i1], bot_verts[i2], expected_normal=DOWN)

    for idx in range(len(points)):
        nxt = (idx + 1) % len(points)
        b0, b1 = bot_verts[idx], bot_verts[nxt]
        t0, t1 = top_verts[idx], top_verts[nxt]
        edge_center = (b0 + b1 + t0 + t1) / 4.0
        outward = edge_center - poly_center
        outward[2] = 0.0
        _append_triangle(positions, normals, b0, b1, t1, outward_hint=outward)
        _append_triangle(positions, normals, b0, t1, t0, outward_hint=outward)

    return positions, normals


# ─────────────────────────────────────────────────────────────────────────────
# USD helpers
# ─────────────────────────────────────────────────────────────────────────────

def _hex_to_gf_vec3(color: str) -> Gf.Vec3f:
    color = color.lstrip("#")
    return Gf.Vec3f(
        int(color[0:2], 16) / 255.0,
        int(color[2:4], 16) / 255.0,
        int(color[4:6], 16) / 255.0,
    )


def _write_mesh_prim(
    stage: Usd.Stage,
    mesh_path: str,
    position_parts: list,
    normal_parts: list,
) -> None:
    pos_array = np.vstack(position_parts).astype(np.float32)
    nrm_array = np.vstack(normal_parts).astype(np.float32)
    n_tris = pos_array.shape[0] // 3

    mesh = UsdGeom.Mesh.Define(stage, mesh_path)
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreatePointsAttr([Gf.Vec3f(*v) for v in pos_array.tolist()])
    mesh.CreateFaceVertexCountsAttr([3] * n_tris)
    mesh.CreateFaceVertexIndicesAttr(list(range(pos_array.shape[0])))
    mesh.CreateNormalsAttr([Gf.Vec3f(*v) for v in nrm_array.tolist()])
    mesh.SetNormalsInterpolation(UsdGeom.Tokens.faceVarying)


def _create_material(
    stage: Usd.Stage,
    mat_scope_path: str,
    layer_name: str,
    color: str,
    opacity: float,
) -> str:
    mat_name = _safe_name(layer_name)
    mat_path = f"{mat_scope_path}/{mat_name}"
    material = UsdShade.Material.Define(stage, mat_path)
    gf_color = _hex_to_gf_vec3(color)

    # UsdPreviewSurface
    ups = UsdShade.Shader.Define(stage, f"{mat_path}/UsdPreviewSurface")
    ups.CreateIdAttr("UsdPreviewSurface")
    ups.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(gf_color)
    ups.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(float(opacity))
    ups.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.12)
    ups.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.55)
    material.CreateSurfaceOutput().ConnectToSource(ups.ConnectableAPI(), "surface")

    # OmniPBR MDL
    mdl = UsdShade.Shader.Define(stage, f"{mat_path}/OmniPBR")
    node_def = UsdShade.NodeDefAPI.Apply(mdl.GetPrim())
    node_def.CreateImplementationSourceAttr(UsdShade.Tokens.sourceAsset)
    node_def.SetSourceAsset(Sdf.AssetPath("OmniPBR.mdl"), "mdl")
    node_def.SetSourceAssetSubIdentifier("OmniPBR", "mdl")
    mdl.CreateInput("diffuse_color_constant", Sdf.ValueTypeNames.Color3f).Set(gf_color)
    mdl.CreateInput("reflection_roughness_constant", Sdf.ValueTypeNames.Float).Set(0.55)
    mdl.CreateInput("metallic_constant", Sdf.ValueTypeNames.Float).Set(0.12)
    mdl.CreateInput("enable_opacity", Sdf.ValueTypeNames.Bool).Set(True)
    mdl.CreateInput("opacity_constant", Sdf.ValueTypeNames.Float).Set(float(opacity))
    material.CreateSurfaceOutput("mdl").ConnectToSource(mdl.ConnectableAPI(), "out")
    material.CreateDisplacementOutput("mdl").ConnectToSource(mdl.ConnectableAPI(), "out")
    material.CreateVolumeOutput("mdl").ConnectToSource(mdl.ConnectableAPI(), "out")

    return mat_path


def _export_to_usd(gds_path: str, cell_name: str, slug: str, out_path: str) -> None:
    """Build a USD stage and write it to out_path.  Runs in a thread."""
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    library = gdstk.read_gds(gds_path)

    # find cell
    cell = None
    for c in library.cells:
        if c.name == cell_name:
            cell = c
            break
    if cell is None:
        raise ValueError(f"Cell {cell_name!r} not found in {gds_path}")

    flat = cell.copy(f"{cell_name}_flat_viewer")
    flat.flatten()
    bbox = flat.bounding_box()
    if bbox is None:
        raise ValueError(f"No geometry in cell {cell_name!r}")

    center_x = float((bbox[0][0] + bbox[1][0]) * 0.5)
    center_y = float((bbox[0][1] + bbox[1][1]) * 0.5)

    grouped: dict[tuple[int, int], list] = {}
    for polygon in flat.polygons:
        key = (polygon.layer, polygon.datatype)
        if key in LAYER_STACK:
            grouped.setdefault(key, []).append(np.asarray(polygon.points, dtype=np.float64))

    # Use forward slashes — USD's path resolver requires them on all platforms.
    stage = Usd.Stage.CreateNew(Path(out_path).as_posix())
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1e-6)

    world = UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(world.GetPrim())

    slug_safe = _safe_name(slug)
    cell_path = f"/World/GDS_{slug_safe}"
    UsdGeom.Xform.Define(stage, cell_path)

    mat_scope = f"{cell_path}/Materials"
    UsdGeom.Scope.Define(stage, mat_scope)

    sorted_layers = sorted(
        grouped.items(),
        key=lambda item: (LAYER_STACK[item[0]]["z_bottom"], item[0][0], item[0][1]),
    )

    for (layer, datatype), polygons in sorted_layers:
        meta = LAYER_STACK[(layer, datatype)]
        layer_safe = _safe_name(meta["name"])

        pos_parts: list = []
        nrm_parts: list = []
        for pts in polygons:
            pos_list, nrm_list = _build_polygon_mesh(pts, meta["z_bottom"], meta["z_top"], center_x, center_y)
            if pos_list:
                pos_parts.append(np.asarray(pos_list, dtype=np.float32))
                nrm_parts.append(np.asarray(nrm_list, dtype=np.float32))

        if not pos_parts:
            continue

        layer_xform = f"{cell_path}/{layer_safe}"
        UsdGeom.Xform.Define(stage, layer_xform)

        mesh_path = f"{layer_xform}/Mesh"
        _write_mesh_prim(stage, mesh_path, pos_parts, nrm_parts)

        mat_path = _create_material(stage, mat_scope, meta["name"], meta["color"], meta["opacity"])

        mesh_prim = stage.GetPrimAtPath(mesh_path)
        binding = UsdShade.MaterialBindingAPI.Apply(mesh_prim)
        binding.Bind(UsdShade.Material(stage.GetPrimAtPath(mat_path)))

    stage.GetRootLayer().Save()


# ─────────────────────────────────────────────────────────────────────────────
# Extension
# ─────────────────────────────────────────────────────────────────────────────

class FalconGDSViewerExtension(omni.ext.IExt):
    """Kit 109 extension: Falcon GDS Viewer."""

    WINDOW_NAME = "Falcon GDS Viewer"

    def on_startup(self, ext_id: str) -> None:
        print("[FalconGDS] Starting up")
        self._ext_id = ext_id
        self._exporting = False
        self._last_exported_path: str | None = None
        self._last_exported_slug: str | None = None
        self._layer_checkboxes: dict[str, ui.AbstractValueModel] = {}

        # extension.py lives at: <repo>/exts/falcon.gds.viewer/falcon/gds/viewer/extension.py
        # parents[5] is the repo root (falcon-gds/)
        _repo_root = Path(__file__).resolve().parents[5]
        default_gds = _repo_root / "data" / "design.gds"
        self._default_gds_path = str(default_gds)
        self._default_out_dir = str(_repo_root / "output" / "usd")

        self._window = ui.Window(self.WINDOW_NAME, width=360, height=600)
        self._build_ui()
        self._on_rtx_toggle(True)

    def on_shutdown(self) -> None:
        print("[FalconGDS] Shutting down")
        if self._window:
            self._window.destroy()
            self._window = None

    # ── UI ────────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        with self._window.frame:
            with ui.ScrollingFrame(
                horizontal_scrollbar_policy=ui.ScrollBarPolicy.SCROLLBAR_ALWAYS_OFF,
                vertical_scrollbar_policy=ui.ScrollBarPolicy.SCROLLBAR_AS_NEEDED,
            ):
                with ui.VStack(spacing=8, height=0):
                    ui.Spacer(height=8)
                    ui.Label(
                        "Falcon GDS Viewer",
                        style={"font_size": 18},
                        height=26,
                        alignment=ui.Alignment.CENTER,
                    )
                    ui.Spacer(height=4)

                    # Dataset
                    with ui.CollapsableFrame("Dataset", height=0, collapsed=False):
                        with ui.VStack(spacing=4):
                            ui.Spacer(height=4)
                            dataset_titles = [d["title"] for d in DETAIL_DATASETS]
                            self._dataset_combo = ui.ComboBox(0, *dataset_titles, height=22)
                            ui.Spacer(height=4)

                    # GDS File
                    with ui.CollapsableFrame("GDS File", height=0, collapsed=False):
                        with ui.VStack(spacing=4):
                            ui.Spacer(height=4)
                            self._gds_path_field = ui.StringField(height=22)
                            self._gds_path_field.model.set_value(self._default_gds_path)
                            ui.Spacer(height=4)

                    # Output Directory
                    with ui.CollapsableFrame("Output Directory", height=0, collapsed=False):
                        with ui.VStack(spacing=4):
                            ui.Spacer(height=4)
                            self._out_dir_field = ui.StringField(height=22)
                            self._out_dir_field.model.set_value(self._default_out_dir)
                            ui.Spacer(height=4)

                    # Export button
                    self._export_button = ui.Button(
                        "Export to USD",
                        height=34,
                        clicked_fn=self._on_export_clicked,
                    )
                    self._export_button.set_style({"Button": {"background_color": 0xFF1A6FBF}})

                    # Status
                    self._status_label = ui.Label(
                        "Ready" if _DEPS_OK else f"Missing deps: {_DEPS_ERROR}",
                        height=18,
                        alignment=ui.Alignment.CENTER,
                        style={"color": 0xFF888888},
                    )

                    # Stage actions (enabled after a successful export)
                    with ui.HStack(spacing=6, height=34):
                        self._open_btn = ui.Button(
                            "Open Stage",
                            height=34,
                            clicked_fn=self._on_open_stage_clicked,
                            enabled=False,
                        )
                        self._open_btn.set_style({"Button": {"background_color": 0xFF2E5E1E}})
                        self._ref_btn = ui.Button(
                            "Reference into Stage",
                            height=34,
                            clicked_fn=self._on_reference_stage_clicked,
                            enabled=False,
                        )
                        self._ref_btn.set_style({"Button": {"background_color": 0xFF1E4E5E}})

                    # Layer visibility
                    with ui.CollapsableFrame("Layer Visibility", height=0, collapsed=False):
                        with ui.VStack(spacing=2):
                            ui.Spacer(height=4)
                            self._layer_vis_stack = ui.VStack(spacing=2)
                            self._rebuild_layer_checkboxes()
                            ui.Spacer(height=4)

                    # Viewport controls
                    with ui.CollapsableFrame("Viewport", height=0, collapsed=False):
                        with ui.VStack(spacing=6):
                            ui.Spacer(height=4)
                            ui.Button(
                                "Fly Mode",
                                height=28,
                                clicked_fn=self._on_fly_mode,
                            )
                            ui.Spacer(height=4)

                    ui.Spacer(height=12)

    def _rebuild_layer_checkboxes(self) -> None:
        """Populate the layer visibility panel."""
        self._layer_checkboxes.clear()
        sorted_layers = sorted(
            LAYER_STACK.values(), key=lambda m: m["z_bottom"]
        )
        with self._layer_vis_stack:
            for meta in sorted_layers:
                layer_safe = _safe_name(meta["name"])
                color_int = self._hex_to_argb(meta["color"], 1.0)
                with ui.HStack(spacing=6, height=22):
                    cb = ui.CheckBox(width=18)
                    cb.model.set_value(True)
                    cb.model.add_value_changed_fn(
                        lambda m, ln=layer_safe: self._on_layer_visibility_changed(ln, m.get_value_as_bool())
                    )
                    self._layer_checkboxes[layer_safe] = cb.model
                    # Colour swatch
                    ui.Rectangle(
                        width=14,
                        height=14,
                        style={"background_color": color_int, "border_radius": 2},
                    )
                    ui.Label(meta["name"], height=18)

    @staticmethod
    def _hex_to_argb(color: str, opacity: float) -> int:
        color = color.lstrip("#")
        r = int(color[0:2], 16)
        g = int(color[2:4], 16)
        b = int(color[4:6], 16)
        a = int(opacity * 255)
        return (a << 24) | (b << 16) | (g << 8) | r  # omni.ui ABGR order

    # ── Export flow ───────────────────────────────────────────────────────────

    def _on_export_clicked(self) -> None:
        if not _DEPS_OK:
            self._status_label.text = f"Missing deps: {_DEPS_ERROR}"
            return
        if self._exporting:
            return

        gds_path = self._gds_path_field.model.get_value_as_string().strip()
        if not gds_path:
            self._status_label.text = "Error: GDS path is empty"
            return

        out_dir = self._out_dir_field.model.get_value_as_string().strip()
        if not out_dir:
            self._status_label.text = "Error: Output directory is empty"
            return

        idx = self._dataset_combo.model.get_item_value_model().get_value_as_int()
        config = DETAIL_DATASETS[idx]

        out_path = str(Path(out_dir).expanduser().resolve() / f"{config['slug']}.usda")

        self._exporting = True
        self._export_button.enabled = False
        self._open_btn.enabled = False
        self._ref_btn.enabled = False
        self._status_label.text = f"Exporting {config['title']}…"
        asyncio.ensure_future(self._async_export(gds_path, config, out_path))

    async def _async_export(self, gds_path: str, config: dict, out_path: str) -> None:
        try:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None, _export_to_usd, gds_path, config["cell"], config["slug"], out_path
            )
            self._last_exported_path = out_path
            self._last_exported_slug = config["slug"]
            self._open_btn.enabled = True
            self._ref_btn.enabled = True
            self._status_label.text = f"Exported: {out_path}"
            print(f"[FalconGDS] Exported to {out_path}")

        except Exception as exc:
            self._status_label.text = f"Error: {exc}"
            print(f"[FalconGDS] Export error: {exc}")
            import traceback
            traceback.print_exc()
        finally:
            self._exporting = False
            self._export_button.enabled = True

    # ── Stage actions ─────────────────────────────────────────────────────────

    def _on_open_stage_clicked(self) -> None:
        if self._last_exported_path is None:
            return
        asyncio.ensure_future(self._async_open_stage())

    async def _async_open_stage(self) -> None:
        try:
            await omni.kit.app.get_app().next_update_async()
            await omni.usd.get_context().open_stage_async(self._last_exported_path)
            for model in self._layer_checkboxes.values():
                model.set_value(True)
            self._status_label.text = f"Opened: {Path(self._last_exported_path).name}"
        except Exception as exc:
            self._status_label.text = f"Error: {exc}"
            print(f"[FalconGDS] Open stage error: {exc}")

    def _on_reference_stage_clicked(self) -> None:
        if self._last_exported_path is None:
            return
        stage = omni.usd.get_context().get_stage()
        if stage is None:
            self._status_label.text = "Error: No active stage. Open a stage first."
            return
        usd_path = Path(self._last_exported_path).as_posix()
        root_layer = stage.GetRootLayer()
        if usd_path not in root_layer.subLayerPaths:
            root_layer.subLayerPaths.insert(0, usd_path)
        for model in self._layer_checkboxes.values():
            model.set_value(True)
        self._status_label.text = f"Referenced: {Path(self._last_exported_path).name}"

    # ── Layer visibility ──────────────────────────────────────────────────────

    def _on_layer_visibility_changed(self, layer_name_safe: str, visible: bool) -> None:
        if self._last_exported_slug is None:
            return
        slug_safe = _safe_name(self._last_exported_slug)
        prim_path = f"/World/GDS_{slug_safe}/{layer_name_safe}"

        stage = omni.usd.get_context().get_stage()
        if stage is None:
            return

        prim = stage.GetPrimAtPath(prim_path)
        if not prim.IsValid():
            return

        imageable = UsdGeom.Imageable(prim)
        if visible:
            imageable.MakeVisible()
        else:
            imageable.MakeInvisible()

    # ── RTX toggle ────────────────────────────────────────────────────────────

    def _on_rtx_toggle(self, enable: bool) -> None:
        settings = carb.settings.get_settings()
        settings.set("/renderer/enabled", "rtx" if enable else "pxr")
        if enable:
            settings.set("/rtx/rendermode", "RaytracedLighting")
        if _VP_UTIL_OK:
            try:
                vp_util.get_active_viewport().viewport_api.request_next_render_frame()
            except Exception:
                pass

    # ── Fly mode ──────────────────────────────────────────────────────────────

    def _on_fly_mode(self) -> None:
        settings = carb.settings.get_settings()
        settings.set("/persistent/app/viewport/camMoveSpeed", 5.0)
        self._status_label.text = "Fly mode: press F in the viewport"
