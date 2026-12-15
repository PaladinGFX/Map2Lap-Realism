"""Validated per-track generation choices; worker environments do not change the generator page's process."""
import json
import math
import os

from app import paths

LEGACY_KEYS = ("infer_sidewalks", "ground_quality", "terrain_cell_m", "parked_cars",
               "tree_spacing_m", "auto_stitch", "generate_ai_line")
REALISM_KEYS = ("ground_mode", "satellite_zoom", "local_dem_paths", "local_dem_feather_m",
                "local_ortho_paths", "road_smoothing", "road_crown_pct")
DEFAULTS = {
    "terrain_cell_m": 2, "parked_cars": True, "tree_spacing_m": 0.0, "ground_quality": "sd",
    "auto_stitch": False, "generate_ai_line": True, "infer_sidewalks": True,
    "ground_mode": "procedural", "satellite_zoom": "auto",
    "local_dem_paths": (), "local_dem_feather_m": 80.0, "local_ortho_paths": (),
    "road_smoothing": 0.0, "road_crown_pct": 0.0,
}


def terrain_cell(value=2):
    """The supported terrain spacing from a build input; old inputs use 2 m. Pure."""
    if type(value) not in (int, float) or value not in (1, 2):
        raise ValueError("Terrain grid must be 1 or 2 m")
    return int(value)


def _checked_zoom(value):
    """Validate satellite zoom ('auto', 17, 18, or 19). Pure."""
    if value == "auto":
        return "auto"
    if isinstance(value, bool) or value is None:
        raise ValueError("Satellite zoom must be auto, 17, 18, or 19")
    if isinstance(value, str) and value.strip() in ("17", "18", "19"):
        return int(value.strip())
    if type(value) is int and value in (17, 18, 19):
        return value
    raise ValueError("Satellite zoom must be auto, 17, 18, or 19")


def _checked_paths(value, label):
    """Validate a list or tuple of GeoTIFF paths as a hashable tuple of strings. Pure."""
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{label} must be a list of file paths")
    out = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{label} entries must be non-empty file paths")
        out.append(item.strip())
    return tuple(out)


def _checked_float(value, lo, hi, label):
    """Validate finite float in [lo, hi]. Pure."""
    if type(value) not in (int, float) or not math.isfinite(value) or not lo <= float(value) <= hi:
        raise ValueError(f"{label} must be {lo:g}–{hi:g}")
    return float(value)


def checked(values):
    """The build choices from saved settings or an API request, with legacy defaults. Pure."""
    grid = terrain_cell(values.get("terrain_cell_m", 2))
    infer = values.get("infer_sidewalks", True)
    if type(infer) is not bool:
        raise ValueError("Infer missing sidewalks must be on or off")
    cars = values.get("parked_cars", True)
    spacing = values.get("tree_spacing_m", 0.0)
    if type(cars) is not bool:
        raise ValueError("Parked cars must be on or off")
    if type(spacing) not in (int, float) or not math.isfinite(spacing) or not 0 <= spacing <= 100:
        raise ValueError("Tree spacing must be 0–100 m")
    quality = values.get("ground_quality", "sd")
    if quality not in ("sd", "hd"):
        raise ValueError("Ground textures must be SD or HD")
    stitch = values.get("auto_stitch", False)
    if type(stitch) is not bool:
        raise ValueError("Auto-Stitch must be on or off")
    generate_ai_line = values.get("generate_ai_line", True)
    if type(generate_ai_line) is not bool:
        raise ValueError("AI line must be on or off")
    ground_mode = values.get("ground_mode", "procedural")
    if ground_mode not in ("procedural", "satellite", "hybrid"):
        raise ValueError("Ground mode must be procedural, satellite, or hybrid")
    sat_zoom = _checked_zoom(values.get("satellite_zoom", "auto"))
    dem_paths = _checked_paths(values.get("local_dem_paths", ()), "Local DEM paths")
    dem_feather = _checked_float(values.get("local_dem_feather_m", 80.0), 0.0, 500.0, "Local DEM feathering (m)")
    ortho_paths = _checked_paths(values.get("local_ortho_paths", ()), "Local orthophoto paths")
    road_smoothing = _checked_float(values.get("road_smoothing", 0.0), 0.0, 1.0, "Road smoothing")
    road_crown_pct = _checked_float(values.get("road_crown_pct", 0.0), 0.0, 3.0, "Road crown (%)")
    return {
        "infer_sidewalks": infer, "ground_quality": quality, "terrain_cell_m": grid, "parked_cars": cars,
        "tree_spacing_m": float(spacing), "auto_stitch": stitch,
        "generate_ai_line": generate_ai_line or bool(values.get("area")),
        "ground_mode": ground_mode, "satellite_zoom": sat_zoom,
        "local_dem_paths": dem_paths, "local_dem_feather_m": dem_feather,
        "local_ortho_paths": ortho_paths, "road_smoothing": road_smoothing,
        "road_crown_pct": road_crown_pct,
    }


def _file_sig(file_paths, extra):
    """Fingerprint local GeoTIFF files for revisit cache invalidation."""
    if not file_paths:
        return ""
    paths.include_engine()
    import localdem
    return localdem.fingerprint(file_paths, extra)


def environment(values):
    """The worker's environment entries for validated build choices. Pure."""
    options = checked(values)
    dem_paths = options["local_dem_paths"]
    ortho_paths = options["local_ortho_paths"]
    return {
        "BNE_INFER_SIDEWALKS": "1" if options["infer_sidewalks"] else "0",
        "BNE_AC_GRID_M": str(options["terrain_cell_m"]),
        "BNE_PARKED_CARS": "1" if options["parked_cars"] else "0",
        "BNE_TREE_SPACING_M": str(options["tree_spacing_m"]),
        "BNE_GROUND_QUALITY": options["ground_quality"],
        "BNE_AUTO_STITCH": "1" if options["auto_stitch"] else "0",
        "M2L_GENERATE_AI_LINE": "1" if options["generate_ai_line"] else "0",
        "BNE_GROUND_MODE": options["ground_mode"],
        "BNE_SAT_ZOOM": str(options["satellite_zoom"]),
        "BNE_ROAD_SMOOTH": f"{options['road_smoothing']:g}",
        "BNE_ROAD_CROWN": f"{options['road_crown_pct']:g}",
        "BNE_LOCAL_DEM_FEATHER_M": f"{options['local_dem_feather_m']:g}",
        "BNE_LOCAL_DEM_PATHS": json.dumps(list(dem_paths)) if dem_paths else "",
        "BNE_LOCAL_DEM_SIG": _file_sig(dem_paths, options["local_dem_feather_m"]),
        "BNE_LOCAL_ORTHO_PATHS": json.dumps(list(ortho_paths)) if ortho_paths else "",
        "BNE_LOCAL_ORTHO_SIG": _file_sig(ortho_paths, 2.0),
    }


def _parse_env_paths(name):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return ()
    if raw.startswith("["):
        data = json.loads(raw)
        if not isinstance(data, list):
            raise ValueError(f"{name} must be a JSON list")
        return tuple(data)
    return tuple(p.strip() for p in raw.split(os.pathsep) if p.strip())


def from_environment():
    """Build choices inherited by this build and its workers."""
    cars, stitch = os.environ.get("BNE_PARKED_CARS", "1"), os.environ.get("BNE_AUTO_STITCH", "0")
    infer = os.environ.get("BNE_INFER_SIDEWALKS", "1")
    if infer not in ("0", "1"):
        raise ValueError("BNE_INFER_SIDEWALKS must be 0 or 1")
    line = os.environ.get("M2L_GENERATE_AI_LINE", "1")
    if line not in ("0", "1"):
        raise ValueError("M2L_GENERATE_AI_LINE must be 0 or 1")
    if cars not in ("0", "1"):
        raise ValueError("BNE_PARKED_CARS must be 0 or 1")
    if stitch not in ("0", "1"):
        raise ValueError("BNE_AUTO_STITCH must be 0 or 1")
    return checked({
        "infer_sidewalks": infer == "1",
        "terrain_cell_m": float(os.environ.get("BNE_AC_GRID_M", "2")),
        "parked_cars": cars == "1",
        "tree_spacing_m": float(os.environ.get("BNE_TREE_SPACING_M", "0")),
        "ground_quality": os.environ.get("BNE_GROUND_QUALITY", "sd"),
        "auto_stitch": stitch == "1",
        "generate_ai_line": line == "1",
        "ground_mode": os.environ.get("BNE_GROUND_MODE", "procedural"),
        "satellite_zoom": os.environ.get("BNE_SAT_ZOOM", "auto"),
        "local_dem_paths": _parse_env_paths("BNE_LOCAL_DEM_PATHS"),
        "local_dem_feather_m": float(os.environ.get("BNE_LOCAL_DEM_FEATHER_M", "80")),
        "local_ortho_paths": _parse_env_paths("BNE_LOCAL_ORTHO_PATHS"),
        "road_smoothing": float(os.environ.get("BNE_ROAD_SMOOTH", "0")),
        "road_crown_pct": float(os.environ.get("BNE_ROAD_CROWN", "0")),
    })
