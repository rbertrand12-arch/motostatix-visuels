"""Redressement approché d'une vue de 3/4 en vue de profil.

Principe : les deux roues sont des cercles situés dans le même plan (plan médian de la moto).
Sur une vue de 3/4 elles apparaissent comme des ellipses de tailles différentes.
On ajuste une ellipse sur le contour bas de chaque pneu, puis on calcule une homographie qui
ramène les deux ellipses à deux cercles de même rayon, posés sur une même ligne de sol.
L'écart entre roues est estimé après correction affine (roue la plus proche) et correction
de perspective (rapport de taille des deux roues). Le résultat est une approximation : il est
marqué « redressée depuis une vue 3/4 » pour contrôle humain.

python3 rectify.py CUT.png OUT.png  (CUT : image détourée RGBA)"""
import math, sys
import numpy as np
from PIL import Image
import cv2
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import process as P  # noqa: E402


def _contour_points(alpha):
    m = (alpha > 128).astype(np.uint8)
    cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cs:
        return np.zeros((0, 2))
    c = max(cs, key=cv2.contourArea)
    return c[:, 0, :].astype(np.float64)


def _fit_wheel(pts, gx, gy, R, rng):
    """Ellipse du pneu : points du contour sous le moyeu présumé, RANSAC sur cv2.fitEllipse."""
    sel = pts[(np.abs(pts[:, 0] - gx) < 1.7 * R) & (pts[:, 1] > gy - 1.15 * R) & (pts[:, 1] <= gy + 3)]
    if len(sel) < 30:
        return None
    best, best_in = None, 0
    for _ in range(300):
        s = sel[rng.choice(len(sel), 8, replace=False)].astype(np.float32)
        try:
            (cx, cy), (w, h), ang = cv2.fitEllipse(s)
        except cv2.error:
            continue
        a, b = sorted((w / 2, h / 2))  # a : demi-petit axe, b : demi-grand axe
        if not (0.45 * R < b < 2.2 * R and a / b > 0.45):
            continue
        # angle du grand axe par rapport à la verticale
        t = math.radians(ang)
        major_vertical = h >= w
        tilt = ang if major_vertical else ang - 90
        tilt = (tilt + 90) % 180 - 90
        if abs(tilt) > 30:
            continue
        # distance algébrique approchée au bord de l'ellipse
        c, s_ = math.cos(t), math.sin(t)
        dx, dy = sel[:, 0] - cx, sel[:, 1] - cy
        u = (dx * c + dy * s_) / (w / 2)
        v = (-dx * s_ + dy * c) / (h / 2)
        r = np.sqrt(u * u + v * v)
        inl = int((np.abs(r - 1) < 0.035).sum())
        if inl > best_in:
            best_in, best = inl, (cx, cy, a, b, tilt)
    if best is None or best_in < 0.35 * len(sel):
        return None
    return {"cx": best[0], "cy": best[1], "a": best[2], "b": best[3], "tilt": best[4], "inliers": best_in / len(sel)}


def _axis_points(e):
    """Extrémités des axes : haut, bas (grand axe) puis gauche, droite (petit axe)."""
    t = math.radians(e["tilt"])
    ux, uy = math.sin(t), -math.cos(t)          # direction « haut » du grand axe
    vx, vy = math.cos(t), math.sin(t)           # direction « droite » du petit axe
    cx, cy, a, b = e["cx"], e["cy"], e["a"], e["b"]
    return [(cx + b * ux, cy + b * uy), (cx - b * ux, cy - b * uy), (cx - a * vx, cy - a * vy), (cx + a * vx, cy + a * vy)]


def _rim_k(rgb, alpha, w):
    """Rapport petit axe / grand axe de la jante (ellipse ajustée sur les contours internes)."""
    gx, gy, R = w["gx"], w["gy"], w["R"]
    g = cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (5, 5), 0)
    e = cv2.Canny(g, 40, 120)
    e[alpha < 128] = 0
    dt = cv2.distanceTransform((e == 0).astype(np.uint8), cv2.DIST_L2, 3)
    H, W = dt.shape
    t = np.linspace(0, 2 * np.pi, 96, endpoint=False)
    best = (1e9, None)
    for cy in np.linspace(gy - 1.25 * R, gy - 0.8 * R, 8):
        for cx in np.linspace(gx - 0.35 * R, gx + 0.35 * R, 9):
            for b in np.linspace(0.5 * R, 1.0 * R, 11):
                for k in np.linspace(0.35, 1.05, 15):
                    for tl in np.radians([-15, -7, 0, 7, 15]):
                        a = k * b
                        x = cx + a * np.cos(t) * np.cos(tl) - b * np.sin(t) * np.sin(tl)
                        y = cy + a * np.cos(t) * np.sin(tl) + b * np.sin(t) * np.cos(tl)
                        ok = (x >= 0) & (x < W) & (y >= 0) & (y < H)
                        if ok.mean() < 0.9:
                            continue
                        sc = float(np.mean(np.minimum(dt[y[ok].astype(int), x[ok].astype(int)], 6)))
                        if sc < best[0]:
                            best = (sc, k)
    return best


DEFAULT_K = 0.72  # vue de 3/4 studio typique (~45°)


def rectify(cut: Image.Image):
    rgba = np.array(cut.convert("RGBA"))
    alpha, rgb = rgba[:, :, 3], rgba[:, :, :3]
    rear, front, _ = P.detect_wheels(alpha)
    left, right = rear, front                       # roues gauche / droite dans l'image
    near, far = (left, right) if left["R"] >= right["R"] else (right, left)
    s = far["R"] / near["R"]
    fits = [_rim_k(rgb, alpha, w) for w in (left, right)]
    ks = [k for sc, k in fits if sc < 1.1]
    if len(ks) == 2 and abs(ks[0] - ks[1]) < 0.15:
        k, k_src = (ks[0] + ks[1]) / 2, "jantes"
    else:
        k, k_src = DEFAULT_K, "défaut"
    if k > 0.9 and s > 0.93:
        return None, {"reason": "déjà de profil"}
    k = min(k, 0.9)
    D = 2 * near["R"]
    dx = abs(right["gx"] - left["gx"]) / k * (2 / (1 + s))
    G = 3 * D
    xl = 1.5 * D
    src = [(left["gx"], left["gy"]), (left["gx"], left["gy"] - 2 * left["R"]),
           (right["gx"], right["gy"]), (right["gx"], right["gy"] - 2 * right["R"])]
    dst = [(xl, G), (xl, G - D), (xl + dx, G), (xl + dx, G - D)]
    H = cv2.getPerspectiveTransform(np.float32(src), np.float32(dst))
    h, w = alpha.shape
    corners = cv2.perspectiveTransform(np.float32([[[0, 0]], [[w, 0]], [[w, h]], [[0, h]]]), H)[:, 0, :]
    mn, mx = corners.min(0), corners.max(0)
    if not np.isfinite(corners).all() or (mx - mn).max() > 3 * max(w, h):
        return None, {"reason": "déformation excessive"}
    # taille de sortie bornée (mémoire) : la moto est ensuite remise à l'échelle standard
    sc = min(1.0, 2400.0 / float((mx - mn).max() + 20))
    T = np.array([[sc, 0, (-mn[0] + 10) * sc], [0, sc, (-mn[1] + 10) * sc], [0, 0, 1]])
    size = (int((mx[0] - mn[0] + 20) * sc), int((mx[1] - mn[1] + 20) * sc))
    out = cv2.warpPerspective(rgba, T @ H, size, flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT,
                              borderValue=(0, 0, 0, 0))
    info = {"rectified_from_3q": True, "k": round(float(k), 2), "k_source": k_src, "perspective": round(float(s), 3)}
    return Image.fromarray(out, "RGBA"), info


if __name__ == "__main__":
    im, info = rectify(Image.open(sys.argv[1]))
    print(info)
    if im is not None:
        im.save(sys.argv[2])
