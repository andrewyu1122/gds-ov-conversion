from __future__ import annotations

from pathlib import Path

import gdstk


ROOT = Path(__file__).resolve().parents[1]
GDS_PATH = ROOT / "data" / "design.gds"

LAYER_STACK = {
    (64, 20): {"name": "N-Well",   "color": "#ba9776", "opacity": 0.24, "z_bottom": -1.0,  "z_top": 0.0},
    (65, 20): {"name": "Diffusion","color": "#43c96b", "opacity": 0.72, "z_bottom": -0.12, "z_top": 0.01},
    (66, 20): {"name": "Poly",     "color": "#ef5d4c", "opacity": 0.84, "z_bottom":  0.0,  "z_top": 0.18},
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


def get_cell(library: gdstk.Library, name: str) -> gdstk.Cell:
    for cell in library.cells:
        if cell.name == name:
            return cell
    raise KeyError(f"Cell not found: {name}")
