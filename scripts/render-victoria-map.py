# /// script
# requires-python = ">=3.11"
# dependencies = ["mapbox-vector-tile", "shapely"]
# ///
"""Render the homepage hero map of Victoria as a small, static SVG.

    uv run scripts/render-victoria-map.py

OpenFreeMap supplies OpenMapTiles vector tiles with OpenStreetMap data (ODbL).
The site displays the matching attribution in its footer.
See https://openfreemap.org/quick_start/ and https://www.openstreetmap.org/copyright.

Set TILE_CACHE=/some/dir to keep downloaded tiles between runs while iterating.
"""

import gzip
import json
import os
from math import ceil, cos, floor, log, pi, radians, sin, tan
from pathlib import Path
from urllib.request import Request, urlopen

from mapbox_vector_tile import decode
from shapely import affinity
from shapely.geometry import LineString, MultiLineString, Polygon, box, shape
from shapely.ops import linemerge, unary_union

ZOOM = 14
# Output frame in SVG units.
WIDTH, HEIGHT = 1800, 1040
# Inner Harbour (Laurel Point) sits left of centre so the harbour, Vic West,
# downtown and James Bay all stay in view once the left edge fades out.
ANCHOR_LON, ANCHOR_LAT = -123.3745, 48.4232
ANCHOR_X, ANCHOR_Y = 0.47, 0.5
METRES_ACROSS = 9000
ROTATION = -9  # degrees; tilts the downtown grid onto a gentle diagonal

OUTPUT = Path(__file__).resolve().parents[1] / "src/assets/atlas/victoria-harbour.svg"

# Just neutrals: the sea is a light grey with only a trace of blue, so the map stays a background.
PALETTE = {
    "land": "#efefef",
    "street": "#fbfbfb",
    "water": "#dadada",
    "shore": "#cfcfcf",
}

# Street widths in SVG units.
ROADS = {
    "major": ({"motorway", "trunk", "primary"}, 6.0),
    "arterial": ({"secondary", "tertiary"}, 4.2),
    "minor": ({"minor"}, 2.2),
}

# Leave out short street stubs so the map reads as shapes, not detail.
MIN_STREET_LENGTH = {"minor": 80, "arterial": 30, "major": 0}


def world(lon, lat):
    """Longitude/latitude to tile units at ZOOM."""
    n = 2**ZOOM
    x = (lon + 180) / 360 * n
    lat_r = radians(lat)
    y = (1 - log(tan(lat_r) + 1 / cos(lat_r)) / pi) / 2 * n
    return x, y


def fetch(url):
    cache = os.environ.get("TILE_CACHE")
    path = None
    if cache:
        path = Path(cache) / url.split("://", 1)[1].replace("/", "_")
        if path.exists():
            return path.read_bytes()
    request = Request(url, headers={"User-Agent": "static-site-map-render/1.0"})
    with urlopen(request, timeout=30) as response:
        data = response.read()
    data = gzip.decompress(data) if data.startswith(b"\x1f\x8b") else data
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return data


def frame():
    """Scale (SVG units per tile unit) and the anchor in tile units."""
    ax, ay = world(ANCHOR_LON, ANCHOR_LAT)
    tile_metres = 40_075_016 * cos(radians(ANCHOR_LAT)) / 2**ZOOM
    scale = WIDTH / (METRES_ACROSS / tile_metres)
    return scale, ax, ay


def to_svg_space(geometry, scale, ax, ay):
    """Tile units → SVG units, rotated about the anchor."""
    cx, cy = ANCHOR_X * WIDTH, ANCHOR_Y * HEIGHT
    g = affinity.affine_transform(
        geometry, [scale, 0, 0, scale, cx - ax * scale, cy - ay * scale]
    )
    return affinity.rotate(g, ROTATION, origin=(cx, cy))


def tile_features():
    scale, ax, ay = frame()
    # Generous padding so rotation never exposes an empty corner.
    half = (WIDTH**2 + HEIGHT**2) ** 0.5 / scale
    template = json.loads(fetch("https://tiles.openfreemap.org/planet"))["tiles"][0]
    view = box(0, 0, WIDTH, HEIGHT).buffer(30)
    for ty in range(floor(ay - half), ceil(ay + half)):
        for tx in range(floor(ax - half), ceil(ax + half)):
            tile = fetch(template.format(z=ZOOM, x=tx, y=ty))
            layers = decode(tile, default_options={"y_coord_down": True})
            for layer, content in layers.items():
                if layer not in {"water", "transportation"}:
                    continue
                k = 1 / content["extent"]
                clip = box(tx, ty, tx + 1, ty + 1)
                for feature in content["features"]:
                    g = affinity.affine_transform(
                        shape(feature["geometry"]), [k, 0, 0, k, tx, ty]
                    )
                    if not g.is_valid:
                        g = g.buffer(0)
                    g = g.intersection(clip)
                    if g.is_empty:
                        continue
                    g = to_svg_space(g, scale, ax, ay)
                    if not g.intersects(view):
                        continue
                    yield layer, feature["properties"], g.intersection(view)


def fmt(v):
    s = f"{v:.1f}"
    s = s.rstrip("0").rstrip(".") if "." in s else s
    return "0" if s == "-0" else s


def ring_path(coords):
    pts = list(coords)
    if len(pts) < 3:
        return ""
    out = [f"M{fmt(pts[0][0])} {fmt(pts[0][1])}"]
    px, py = pts[0]
    for x, y in pts[1:-1]:
        out.append(f"l{fmt(x - px)} {fmt(y - py)}")
        px, py = x, y
    return "".join(out) + "z"


def polys(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    if hasattr(geometry, "geoms"):
        return [p for g in geometry.geoms for p in polys(g)]
    return []


def area_path(geometry):
    parts = []
    for p in polys(geometry):
        parts.append(ring_path(p.exterior.coords))
        parts.extend(ring_path(r.coords) for r in p.interiors)
    return "".join(parts)


def lines(geometry):
    if geometry.is_empty:
        return []
    if isinstance(geometry, LineString):
        return [geometry]
    if hasattr(geometry, "geoms"):
        return [l for g in geometry.geoms for l in lines(g)]
    return []


def line_path(geometry):
    out = []
    for ln in lines(geometry):
        pts = list(ln.coords)
        if len(pts) < 2:
            continue
        out.append(f"M{fmt(pts[0][0])} {fmt(pts[0][1])}")
        px, py = pts[0]
        for x, y in pts[1:]:
            out.append(f"l{fmt(x - px)} {fmt(y - py)}")
            px, py = x, y
    return "".join(out)


def main():
    buckets = {"water": [], **{name: [] for name in ROADS}}
    for layer, props, g in tile_features():
        kind = props.get("class")
        if layer == "water" and kind != "swimming_pool":
            buckets["water"].append(g)
        elif layer == "transportation" and props.get("brunnel") != "tunnel":
            for name, (classes, _) in ROADS.items():
                if kind in classes:
                    buckets[name].extend(lines(g))

    water = unary_union(buckets["water"]).buffer(2).buffer(-2).simplify(1.2)
    water = unary_union([p for p in polys(water) if p.area > 250])

    merged = {}
    for name in ROADS:
        merged[name] = linemerge(MultiLineString(buckets[name])) if buckets[name] else None
        if merged[name] is not None:
            kept = [l for l in lines(merged[name].simplify(1.2)) if l.length >= MIN_STREET_LENGTH[name]]
            merged[name] = MultiLineString(kept) if kept else None

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'width="{WIDTH}" height="{HEIGHT}" preserveAspectRatio="xMidYMid slice">',
        "<!-- Map data © OpenStreetMap contributors (ODbL), © OpenMapTiles, via OpenFreeMap -->",
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{PALETTE["land"]}"/>',
        '<g fill="none" stroke-linecap="round" stroke-linejoin="round">',
    ]
    for name in ("minor", "arterial", "major"):
        if merged[name] is None:
            continue
        width = ROADS[name][1]
        svg.append(
            f'<path stroke="{PALETTE["street"]}" stroke-width="{width}" d="{line_path(merged[name])}"/>'
        )
    svg.append("</g>")
    svg.append(
        f'<path fill="{PALETTE["water"]}" stroke="{PALETTE["shore"]}" stroke-width="1.2" '
        f'stroke-linejoin="round" d="{area_path(water)}"/>'
    )
    svg.append("</svg>")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text("\n".join(svg) + "\n")
    print(f"wrote {OUTPUT} ({OUTPUT.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
