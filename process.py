"""MotoStatix — chaîne de traitement des visuels de profil.

Entrée : une image de moto de profil (roue avant à droite), n'importe quel fond.
Sortie : WebP 1536x1024 sur le fond standard MotoStatix, cadrage normalisé
(axes de roues et sol aux mêmes positions que les visuels existants) +
JSON des 7 points d'ergonomie pré-positionnés (format moto_ergo_geometry).

Usage : python3 -I process.py IMAGE --id UUID --slug SLUG --category CAT --out DIR [--flip]
"""
import argparse, hashlib, json, math, os, sys
import numpy as np
from PIL import Image, ImageFilter

W, H = 1536, 1024
# Cadrage cible, médianes des 55 visuels calibrés à la main.
TARGET_REAR_AXLE_X = 0.196 * W     # ~301 px
TARGET_FRONT_AXLE_X = 0.822 * W    # ~1262 px
TARGET_GROUND_Y = 945
SAFE = dict(left=24, right=W - 24, top=60, logo_x=1270, logo_bottom=250)

# Positions relatives (origine axe arrière, unité = empattement, y vers le bas
# depuis la ligne des axes) — médianes mesurées sur les visuels existants.
PRIORS = {
    "standard": {"seat": (0.277, -0.336), "grip": (0.667, -0.492), "peg": (0.338, -0.021)},
    "custom":   {"seat": (0.270, -0.250), "grip": (0.640, -0.460), "peg": (0.620, -0.010)},
    "scooter":  {"seat": (0.340, -0.360), "grip": (0.640, -0.500), "peg": (0.580, -0.040)},
}

HERE = os.path.dirname(os.path.abspath(__file__))
_session = None


def family(category: str) -> str:
    c = (category or "").lower()
    if "scooter" in c or "roues" in c:
        return "scooter"
    if any(k in c for k in ("custom", "cruiser", "bobber", "chopper")):
        return "custom"
    return "standard"


def cutout(img: Image.Image) -> Image.Image:
    global _session
    from rembg import remove, new_session
    if _session is None:
        _session = new_session("isnet-general-use")
    img = img.convert("RGB")
    if max(img.size) > 1800:  # évite les images géantes (mémoire du runner)
        img.thumbnail((1800, 1800))
    return remove(img, session=_session, post_process_mask=True)


def bottom_profile(alpha: np.ndarray, thr=128):
    """Pour chaque colonne, ordonnée du pixel opaque le plus bas (-1 si vide)."""
    m = alpha >= thr
    h = m.shape[0]
    rev = m[::-1, :]
    has = rev.any(axis=0)
    idx = h - 1 - rev.argmax(axis=0)
    return np.where(has, idx, -1)


def top_profile(alpha: np.ndarray, thr=128):
    m = alpha >= thr
    has = m.any(axis=0)
    return np.where(has, m.argmax(axis=0), -1)


def fit_wheel(profile: np.ndarray, x0: int, x1: int):
    """Trouve le point bas d'une roue dans [x0, x1] puis ajuste le rayon sur
    l'arc inférieur du pneu (maximisation du nombre de colonnes compatibles)."""
    seg = profile[x0:x1].astype(float)
    valid = seg >= 0
    if not valid.any():
        return None
    gy = seg[valid].max()
    # centre de la zone de contact (colonnes à moins de 2 px du point le plus bas)
    near = np.where(valid & (seg >= gy - 2))[0]
    gx = x0 + float(np.median(near))
    best = None
    xs = np.arange(len(profile))
    for R in range(60, 420, 2):
        lo, hi = int(gx - 0.55 * R), int(gx + 0.55 * R)
        lo, hi = max(lo, 0), min(hi, len(profile))
        dx = xs[lo:hi] - gx
        arc = gy - (R - np.sqrt(np.maximum(R * R - dx * dx, 0)))
        p = profile[lo:hi].astype(float)
        ok = (p >= 0) & (np.abs(p - arc) <= 3.0)
        score = ok.mean() if len(p) else 0
        if best is None or score > best[0] + 1e-9:
            best = (score, R)
    score, R = best
    return {"gx": gx, "gy": gy, "R": float(R), "fit": float(score)}


def refine_hough(gray: np.ndarray, w: dict):
    """Cherche le cercle du pneu (Hough) tangent au sol au point détecté."""
    import cv2
    R = w["R"]
    best = None
    for lo, hi in ((0.7, 1.25),):
        circles = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, dp=1.2, minDist=8, param1=90, param2=28,
                                   minRadius=int(R * lo), maxRadius=int(R * hi))
        if circles is None:
            continue
        for cx, cy, r in circles[0]:
            # le cercle doit toucher le sol au point de contact
            err = abs(cx - w["gx"]) + abs((cy + r) - w["gy"]) * 1.5
            if err < 0.12 * R and (best is None or err < best[0]):
                best = (err, cx, cy, r)
    if best:
        _, cx, cy, r = best
        return {**w, "R": float(w["gy"] - cy), "hough": True}
    return {**w, "hough": False}


def detect_wheels(alpha: np.ndarray, rgb: np.ndarray | None = None):
    prof = bottom_profile(alpha)
    cols = np.where(prof >= 0)[0]
    if len(cols) == 0:
        raise ValueError("aucune moto détectée après détourage")
    x_min, x_max = cols.min(), cols.max()
    mid = (x_min + x_max) // 2
    rear = fit_wheel(prof, x_min, mid)
    front = fit_wheel(prof, mid, x_max + 1)
    # Roue mal ajustée : on reprend le rayon de l'autre roue (souvent proche).
    if rear["fit"] < 0.8 <= front["fit"]:
        rear = {**rear, "R": front["R"] * 0.97, "borrowed": True}
    elif front["fit"] < 0.8 <= rear["fit"]:
        front = {**front, "R": rear["R"] / 0.97, "borrowed": True}
    if rgb is not None:
        import cv2
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        gray = cv2.medianBlur(gray, 5)
        rear, front = refine_hough(gray, rear), refine_hough(gray, front)
    return rear, front, (x_min, x_max)


def frame(cut: Image.Image):
    """Met la moto détourée à l'échelle et à la position standard."""
    a = np.array(cut.split()[-1])
    rear, front, _ = detect_wheels(a)
    rax, fax = rear["gx"], front["gx"]
    wb_src = fax - rax
    if wb_src <= 0:
        raise ValueError("roues mal détectées (empattement négatif)")
    scale = (TARGET_FRONT_AXLE_X - TARGET_REAR_AXLE_X) / wb_src
    bbox = cut.getbbox()
    ground_src = max(rear["gy"], front["gy"])

    def placement(s):
        ox = TARGET_REAR_AXLE_X - rax * s
        oy = TARGET_GROUND_Y - ground_src * s
        bx0, by0, bx1, by1 = [v * s for v in bbox]
        return ox, oy, (bx0 + ox, by0 + oy, bx1 + ox, by1 + oy)

    ox, oy, b = placement(scale)
    # Réduction si la moto déborde (valises, top-case, rétros) ou touche le logo.
    for _ in range(40):
        over = b[0] < SAFE["left"] or b[2] > SAFE["right"] or b[1] < SAFE["top"]
        logo = b[2] > SAFE["logo_x"] and b[1] < SAFE["logo_bottom"] and _hits_logo(cut, scale, ox, oy)
        if not (over or logo):
            break
        scale *= 0.97
        ox, oy, b = placement(scale)
        # recentrer horizontalement la moto réduite
        shift = (SAFE["left"] + SAFE["right"]) / 2 - (b[0] + b[2]) / 2
        ox += shift
        b = (b[0] + shift, b[1], b[2] + shift, b[3])
    return scale, ox, oy, rear, front


def _flat_rgb(cut: Image.Image) -> np.ndarray:
    bg = Image.new("RGBA", cut.size, (128, 128, 128, 255))
    return np.array(Image.alpha_composite(bg, cut).convert("RGB"))


def _hits_logo(cut, s, ox, oy):
    a = np.array(cut.split()[-1].resize((max(1, int(cut.width * s)), max(1, int(cut.height * s)))))
    x0 = int(SAFE["logo_x"] - ox)
    y1 = int(SAFE["logo_bottom"] - oy)
    if x0 >= a.shape[1] or y1 <= 0:
        return False
    sub = a[: max(0, y1), max(0, x0):]
    return bool((sub > 128).any())


def compose(cut: Image.Image, scale, ox, oy):
    bg = Image.open(os.path.join(HERE, "assets", "fond.png")).convert("RGBA")
    bike = cut.resize((int(round(cut.width * scale)), int(round(cut.height * scale))), Image.LANCZOS)
    # ombre portée douce sous la moto
    a = np.array(bike.split()[-1])
    cols = np.where(a.max(axis=0) > 128)[0]
    shadow = Image.new("L", (W, H), 0)
    if len(cols):
        from PIL import ImageDraw
        d = ImageDraw.Draw(shadow)
        x0, x1 = ox + cols.min(), ox + cols.max()
        d.ellipse([x0 + 20, TARGET_GROUND_Y - 10, x1 - 20, TARGET_GROUND_Y + 14], fill=90)
        shadow = shadow.filter(ImageFilter.GaussianBlur(14))
    dark = Image.new("RGBA", (W, H), (40, 46, 56, 0))
    dark.putalpha(shadow)
    out = Image.alpha_composite(bg, dark)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    layer.paste(bike, (int(round(ox)), int(round(oy))), bike)
    return Image.alpha_composite(out, layer).convert("RGB"), layer


def ergonomic_points(layer: Image.Image, rear, front, scale, ox, oy, category):
    def tx(x): return x * scale + ox
    def ty(y): return y * scale + oy
    rg = (tx(rear["gx"]), ty(rear["gy"]))
    fg = (tx(front["gx"]), ty(front["gy"]))
    ra = (rg[0], rg[1] - rear["R"] * scale)
    fa = (fg[0], fg[1] - front["R"] * scale)
    wb = fa[0] - ra[0]
    axle_y = (ra[1] + fa[1]) / 2
    pri = PRIORS[family(category)]
    pts = {k: (ra[0] + px * wb, axle_y + py * wb) for k, (px, py) in pri.items()}
    # Affinage de la selle : surface supérieure de la silhouette autour de x prévu.
    top = top_profile(np.array(layer.split()[-1]))
    sx = int(pts["seat"][0])
    lo, hi = max(sx - 25, 0), min(sx + 25, W)
    band = top[lo:hi]
    band = band[band >= 0]
    if len(band):
        sy = float(np.median(band)) + 6
        if abs(sy - pts["seat"][1]) < 0.09 * wb:
            pts["seat"] = (pts["seat"][0], sy)
    r = lambda p: {"x": round(p[0], 1), "y": round(p[1], 1)}
    return {
        "peg": r(pts["peg"]), "grip": r(pts["grip"]), "seat": r(pts["seat"]),
        "rearAxle": r(ra), "frontAxle": r(fa), "rearGround": r(rg), "frontGround": r(fg),
    }, {"rear_fit": rear["fit"], "front_fit": front["fit"], "rear_R": rear["R"] * scale, "front_R": front["R"] * scale}


def run(src, out_dir, slug, moto_id, category, flip=False, already_cut=False):
    img = Image.open(src)
    if flip:
        img = img.transpose(Image.FLIP_LEFT_RIGHT)
    cut = img.convert("RGBA") if already_cut else cutout(img)
    scale, ox, oy, rear, front = frame(cut)
    final, layer = compose(cut, scale, ox, oy)
    os.makedirs(out_dir, exist_ok=True)
    webp = os.path.join(out_dir, slug + ".webp")
    final.save(webp, "WEBP", quality=86, method=6)
    data = open(webp, "rb").read()
    pts, diag = ergonomic_points(layer, rear, front, scale, ox, oy, category)
    warnings = []
    if min(diag["rear_fit"], diag["front_fit"]) < 0.55:
        warnings.append("roue mal détectée : vérifier axes et points bas")
    if abs(diag["rear_R"] - diag["front_R"]) > 0.35 * max(diag["rear_R"], diag["front_R"]):
        warnings.append("rayons de roues très différents")
    meta = {
        "moto_id": moto_id, "slug": slug, "file": slug + ".webp", "category": category,
        "image_width_px": W, "image_height_px": H,
        "image_sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
        "pixel_points": pts, "diagnostic": diag, "warnings": warnings,
        "flipped": flip, "source_file": os.path.basename(src),
    }
    with open(os.path.join(out_dir, slug + ".json"), "w") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    return meta


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--id", required=True)
    ap.add_argument("--slug", required=True)
    ap.add_argument("--category", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--flip", action="store_true")
    a = ap.parse_args()
    print(json.dumps(run(a.image, a.out, a.slug, a.id, a.category, a.flip), ensure_ascii=False))
