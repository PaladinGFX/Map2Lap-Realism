"""Blender shop windows, facade signs and projecting signs mounted on generated buildings."""
from pathlib import Path

SHOPFRONTS = {"shop_picture": "Picture shop window", "shop_transom": "Transom shop window",
              "shop_alpine": "Alpine timber shop window", "shop_awning": "Shop window with awning"}
WALL_SIGNS = {"sign_fascia": "Shop fascia", "sign_carved": "Carved inn sign", "sign_metal": "Metal nameplate"}
BLADES = {"blade_hotel": "Vertical hotel sign", "blade_inn": "Wrought-iron inn sign"}

# Printable width, height, centre Y and Z, distance of each blade face from X=0.
# The lettering plane clears the painted board by 2–3 mm in local model space.
LETTER_AREAS = {"sign_fascia": (3.40, .31, 0., .108, 0.), "sign_carved": (1.73, .33, 0., .153, 0.),
                "sign_metal": (1.46, .32, 0., .068, 0.), "blade_hotel": (.46, 1.47, 0., .52, .073),
                "blade_inn": (.60, .30, -.15, .55, .045)}

_FOLDER = Path(__file__).resolve().parents[2] / "assets" / "house-shopfronts"


def path(style):
    """Return the standalone GLB for a catalogued shopfront, wall sign or blade. Pure."""
    if style not in SHOPFRONTS and style not in WALL_SIGNS and style not in BLADES:
        raise ValueError("Unknown shop window or sign model")
    return _FOLDER / (style + ".glb")
