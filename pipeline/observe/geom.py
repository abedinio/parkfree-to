"""Image geometry: Mapillary detection outlines, pixel -> bearing / ground distance -> ground point.

Detection geometry is a base64 vector tile (extent 4096) whose coordinates, divided by the extent, are the
normalised image position (x right, y down from the top-left corner).

Bearings: for a panorama (equirectangular), the centre column looks along computed_compass_angle (+ the
configured offset) and each column is 360/width degrees. For a perspective image, the focal length is
camera_parameters[0] in units of the larger image side. Ground distance: a level camera at camera_height_m sees
the ground point under a box's bottom edge at depression angle a below the horizon: distance = h / tan(a).
"""
from __future__ import annotations

import base64
import math

DEFAULT_FOCAL = 0.85      # typical phone camera, in units of the larger image side, when camera_parameters is missing


def decode(b64: str) -> list[list[tuple[float, float]]]:
    """Base64 vector tile -> outer rings in normalised image coordinates (x, y in 0..1, y down)."""
    import mapbox_vector_tile
    tile = mapbox_vector_tile.decode(base64.b64decode(b64), default_options={"y_coord_down": True})
    rings = []
    for layer in tile.values():
        ext = layer.get("extent", 4096)
        for f in layer.get("features", []):
            g = f["geometry"]
            polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"] if g["type"] == "MultiPolygon" else []
            for poly in polys:
                if poly:
                    rings.append([(x / ext, y / ext) for x, y in poly[0]])
    return rings


def bbox(rings) -> tuple[float, float, float, float]:
    xs = [x for r in rings for x, _ in r]
    ys = [y for r in rings for _, y in r]
    return min(xs), min(ys), max(xs), max(ys)


def is_pano(img: dict) -> bool:
    return bool(img.get("is_pano")) or img.get("camera_type") in ("equirectangular", "spherical")


def _focal_px(img: dict) -> float:
    cp = img.get("camera_parameters") or []
    f = cp[0] if cp and cp[0] else DEFAULT_FOCAL
    return f * max(img.get("width") or 1, img.get("height") or 1)


def compass(img: dict) -> float:
    c = img.get("computed_compass_angle")
    return float(c if c is not None else img.get("compass_angle") or 0.0)


def bearing(x: float, img: dict, pano_offset: float = 0.0) -> float:
    """Normalised column x -> compass bearing in degrees (0 = north, clockwise)."""
    if is_pano(img):
        b = compass(img) + pano_offset + (x - 0.5) * 360.0
    else:
        w = img.get("width") or 1
        b = compass(img) + math.degrees(math.atan((x - 0.5) * w / _focal_px(img)))
    return b % 360.0


def depression(y: float, img: dict) -> float:
    """Normalised row y -> degrees below the horizon (level camera)."""
    if is_pano(img):
        return (y - 0.5) * 180.0
    h = img.get("height") or 1
    return math.degrees(math.atan((y - 0.5) * h / _focal_px(img)))


def distance(y_bottom: float, img: dict, camera_height: float) -> float | None:
    """Ground distance to the point under a box's bottom edge; None at or above the horizon."""
    a = depression(y_bottom, img)
    if a < 1.0:
        return None
    return camera_height / math.tan(math.radians(a))


def offset(x0: float, y0: float, bearing_deg: float, dist: float) -> tuple[float, float]:
    """Move dist metres from (x0, y0) (a metric CRS, y north) along a compass bearing."""
    r = math.radians(bearing_deg)
    return x0 + dist * math.sin(r), y0 + dist * math.cos(r)


def rel_bearing(b: float, heading: float) -> float:
    """Signed angle from heading to b, in -180..180 (positive = to the right)."""
    return (b - heading + 540.0) % 360.0 - 180.0
