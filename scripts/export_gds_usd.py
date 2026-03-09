"""Export SKY130 GDSII cells to USD (.usda) files for Omniverse.

Usage (from repo root):

  Linux / macOS:
    venv/bin/python scripts/export_gds_usd.py --slug bandgap --outdir output/usd

  Windows:
    venv\\Scripts\\python scripts\\export_gds_usd.py --slug bandgap --outdir output/usd

Requires: gdstk, mapbox-earcut, numpy, usd-core
  pip install gdstk mapbox-earcut numpy usd-core
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

# ── third-party ──────────────────────────────────────────────────────────────
try:
    import gdstk
    import mapbox_earcut as earcut
    import numpy as np
except ImportError as exc:
    sys.exit(f"Missing dependency: {exc}\n  pip install gdstk mapbox-earcut numpy")

try:
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade
except ImportError as exc:
    sys.exit(f"Missing dependency: {exc}\n  pip install usd-core")

# ── local helpers (same scripts/ directory) ──────────────────────────────────
_SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_SCRIPTS_DIR))

from sky130_common import DETAIL_DATASETS, GDS_PATH, LAYER_STACK, ROOT, get_cell  # noqa: E402

# ── geometry helpers (Z-up) ───────────────────────────────────────────────────

def sanitize_vertices(points: np.ndarray) -> np.ndarray:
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


def append_triangle(
    positions: list,
    normals: list,
    a: np.ndarray,
    b: np.ndarray,
    c: np.ndarray,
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


def build_polygon_mesh(
    points: np.ndarray,
    z_bottom: float,
    z_top: float,
    center_x: float,
    center_y: float,
) -> tuple[list, list]:
    points = sanitize_vertices(points)
    if len(points) < 3:
        return [], []

    UP   = np.array([0.0, 0.0,  1.0], dtype=np.float32)
    DOWN = np.array([0.0, 0.0, -1.0], dtype=np.float32)

    positions: list = []
    normals: list = []
    ring_end_indices = np.array([len(points)], dtype=np.uint32)
    triangles = earcut.triangulate_float64(points, ring_end_indices).reshape(-1, 3)

    def lift(p: np.ndarray, h: float) -> np.ndarray:
        return np.array([p[0] - center_x, p[1] - center_y, h], dtype=np.float32)

    top_verts = np.array([lift(p, z_top)    for p in points], dtype=np.float32)
    bot_verts = np.array([lift(p, z_bottom) for p in points], dtype=np.float32)
    poly_center = np.array(
        [points[:, 0].mean() - center_x, points[:, 1].mean() - center_y, (z_bottom + z_top) * 0.5],
        dtype=np.float32,
    )

    for i0, i1, i2 in triangles:
        append_triangle(positions, normals, top_verts[i0], top_verts[i1], top_verts[i2], expected_normal=UP)
        append_triangle(positions, normals, bot_verts[i0], bot_verts[i1], bot_verts[i2], expected_normal=DOWN)

    for idx in range(len(points)):
        nxt = (idx + 1) % len(points)
        b0, b1 = bot_verts[idx], bot_verts[nxt]
        t0, t1 = top_verts[idx], top_verts[nxt]
        edge_center = (b0 + b1 + t0 + t1) / 4.0
        outward = edge_center - poly_center
        outward[2] = 0.0
        append_triangle(positions, normals, b0, b1, t1, outward_hint=outward)
        append_triangle(positions, normals, b0, t1, t0, outward_hint=outward)

    return positions, normals


# ── helpers ───────────────────────────────────────────────────────────────────

_SAFE_RE = re.compile(r"[^A-Za-z0-9_]")


def _safe_name(name: str) -> str:
    return _SAFE_RE.sub("_", name)


def _hex_to_gf_vec3(color: str) -> Gf.Vec3f:
    color = color.lstrip("#")
    r = int(color[0:2], 16) / 255.0
    g = int(color[2:4], 16) / 255.0
    b = int(color[4:6], 16) / 255.0
    return Gf.Vec3f(r, g, b)


# ── material creation ─────────────────────────────────────────────────────────

def _create_material(stage: Usd.Stage, mat_scope_path: str, layer_name: str, color: str, opacity: float) -> str:
    mat_name = _safe_name(layer_name)
    mat_path = f"{mat_scope_path}/{mat_name}"

    material = UsdShade.Material.Define(stage, mat_path)
    gf_color = _hex_to_gf_vec3(color)

    # UsdPreviewSurface (Storm / Hydra rasterizer)
    ups_shader = UsdShade.Shader.Define(stage, f"{mat_path}/UsdPreviewSurface")
    ups_shader.CreateIdAttr("UsdPreviewSurface")
    ups_shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(gf_color)
    ups_shader.CreateInput("opacity",      Sdf.ValueTypeNames.Float).Set(float(opacity))
    ups_shader.CreateInput("metallic",     Sdf.ValueTypeNames.Float).Set(0.12)
    ups_shader.CreateInput("roughness",    Sdf.ValueTypeNames.Float).Set(0.55)
    material.CreateSurfaceOutput().ConnectToSource(ups_shader.ConnectableAPI(), "surface")

    # OmniPBR MDL (RTX renderer)
    mdl_shader = UsdShade.Shader.Define(stage, f"{mat_path}/OmniPBR")
    node_def_api = UsdShade.NodeDefAPI.Apply(mdl_shader.GetPrim())
    node_def_api.CreateImplementationSourceAttr(UsdShade.Tokens.sourceAsset)
    node_def_api.SetSourceAsset(Sdf.AssetPath("OmniPBR.mdl"), "mdl")
    node_def_api.SetSourceAssetSubIdentifier("OmniPBR", "mdl")
    mdl_shader.CreateInput("diffuse_color_constant",       Sdf.ValueTypeNames.Color3f).Set(gf_color)
    mdl_shader.CreateInput("reflection_roughness_constant",Sdf.ValueTypeNames.Float).Set(0.55)
    mdl_shader.CreateInput("metallic_constant",            Sdf.ValueTypeNames.Float).Set(0.12)
    mdl_shader.CreateInput("enable_opacity",               Sdf.ValueTypeNames.Bool).Set(True)
    mdl_shader.CreateInput("opacity_constant",             Sdf.ValueTypeNames.Float).Set(float(opacity))
    material.CreateSurfaceOutput("mdl").ConnectToSource(mdl_shader.ConnectableAPI(), "out")
    material.CreateDisplacementOutput("mdl").ConnectToSource(mdl_shader.ConnectableAPI(), "out")
    material.CreateVolumeOutput("mdl").ConnectToSource(mdl_shader.ConnectableAPI(), "out")

    return mat_path


# ── mesh writing ──────────────────────────────────────────────────────────────

def _write_mesh_prim(
    stage: Usd.Stage,
    mesh_path: str,
    positions: list[np.ndarray],
    normals: list[np.ndarray],
) -> None:
    pos_array = np.vstack(positions).astype(np.float32)
    nrm_array = np.vstack(normals).astype(np.float32)
    n_tris = pos_array.shape[0] // 3

    mesh_prim = UsdGeom.Mesh.Define(stage, mesh_path)
    mesh_prim.CreateDoubleSidedAttr(True)
    mesh_prim.CreatePointsAttr([Gf.Vec3f(*v) for v in pos_array.tolist()])
    mesh_prim.CreateFaceVertexCountsAttr([3] * n_tris)
    mesh_prim.CreateFaceVertexIndicesAttr(list(range(pos_array.shape[0])))
    mesh_prim.CreateNormalsAttr([Gf.Vec3f(*v) for v in nrm_array.tolist()])
    mesh_prim.SetNormalsInterpolation(UsdGeom.Tokens.faceVarying)


# ── export function ───────────────────────────────────────────────────────────

def export_cell_usd(library: gdstk.Library, config: dict, out_dir: Path) -> None:
    slug = config["slug"]
    cell_name = config["cell"]

    cell = get_cell(library, cell_name)
    flat = cell.copy(f"{cell_name}_flat_usd")
    flat.flatten()

    bbox = flat.bounding_box()
    if bbox is None:
        raise ValueError(f"No geometry in cell {cell_name!r}")

    center_x = float((bbox[0][0] + bbox[1][0]) * 0.5)
    center_y = float((bbox[0][1] + bbox[1][1]) * 0.5)

    grouped: dict[tuple[int, int], list[np.ndarray]] = {}
    ignored = Counter()
    for polygon in flat.polygons:
        key = (polygon.layer, polygon.datatype)
        if key not in LAYER_STACK:
            ignored[key] += 1
            continue
        grouped.setdefault(key, []).append(np.asarray(polygon.points, dtype=np.float64))

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{slug}.usda"

    # Use forward slashes — USD's path resolver requires them on all platforms.
    stage = Usd.Stage.CreateNew(out_path.as_posix())
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1e-6)  # 1 unit = 1 µm

    world = UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(world.GetPrim())

    slug_safe = _safe_name(slug)
    cell_xform_path = f"/World/GDS_{slug_safe}"
    UsdGeom.Xform.Define(stage, cell_xform_path)
    UsdGeom.Scope.Define(stage, f"{cell_xform_path}/Materials")

    sorted_layers = sorted(
        grouped.items(),
        key=lambda item: (LAYER_STACK[item[0]]["z_bottom"], item[0][0], item[0][1]),
    )

    total_vertices = 0
    rendered_layers = 0

    for (layer, datatype), polygons in sorted_layers:
        meta = LAYER_STACK[(layer, datatype)]
        layer_safe = _safe_name(meta["name"])

        position_parts: list[np.ndarray] = []
        normal_parts: list[np.ndarray] = []
        for pts in polygons:
            pos_list, nrm_list = build_polygon_mesh(pts, meta["z_bottom"], meta["z_top"], center_x, center_y)
            if pos_list:
                position_parts.append(np.asarray(pos_list, dtype=np.float32))
                normal_parts.append(np.asarray(nrm_list, dtype=np.float32))

        if not position_parts:
            continue

        layer_xform_path = f"{cell_xform_path}/{layer_safe}"
        UsdGeom.Xform.Define(stage, layer_xform_path)

        mesh_path = f"{layer_xform_path}/Mesh"
        _write_mesh_prim(stage, mesh_path, position_parts, normal_parts)

        mat_path = _create_material(stage, f"{cell_xform_path}/Materials", meta["name"], meta["color"], meta["opacity"])

        binding_api = UsdShade.MaterialBindingAPI.Apply(stage.GetPrimAtPath(mesh_path))
        binding_api.Bind(UsdShade.Material(stage.GetPrimAtPath(mat_path)))

        total_vertices += sum(p.shape[0] for p in position_parts)
        rendered_layers += 1

    stage.GetRootLayer().Save()

    size_um = (float(bbox[1][0] - bbox[0][0]), float(bbox[1][1] - bbox[0][1]))
    print(
        f"wrote {out_path.relative_to(ROOT)}  "
        f"layers={rendered_layers}  vertices={total_vertices}  "
        f"size_um=({size_um[0]:.2f},{size_um[1]:.2f})  "
        f"ignored={sum(ignored.values())}"
    )


# ── CLI ───────────────────────────────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export SKY130 GDSII cells to USD (.usda).")
    parser.add_argument("--slug", action="append", dest="slugs",
                        help="Dataset slug to export (repeatable). Defaults to all.")
    parser.add_argument("--outdir", default="output/usd",
                        help="Output directory relative to repo root (default: output/usd).")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    configs = DETAIL_DATASETS
    if args.slugs:
        selected = set(args.slugs)
        configs = [c for c in DETAIL_DATASETS if c["slug"] in selected]
        missing = sorted(selected - {c["slug"] for c in configs})
        if missing:
            raise SystemExit(f"Unknown slug(s): {', '.join(missing)}")

    out_dir = ROOT / args.outdir
    library = gdstk.read_gds(str(GDS_PATH))
    for config in configs:
        export_cell_usd(library, config, out_dir)


if __name__ == "__main__":
    main()
