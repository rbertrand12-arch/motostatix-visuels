"""Classe les photos candidates d'un lot : vrai profil ? sens ? cadrage complet ?
Écrit picks/<slug>.json (classement) et des planches de revue (3 meilleures en grand).
Usage : python3 -I auto_pick.py sources/lot01-mp picks/lot01 [slug ...]"""
import json, os, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import process as P

src, out = sys.argv[1], sys.argv[2]
only = set(sys.argv[3:])
os.makedirs(out, exist_ok=True)
try:
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 22)
except OSError:
    font = ImageFont.load_default()


def score(cut: Image.Image):
    a = np.array(cut.split()[-1])
    m = a > 128
    if m.sum() < 5000:
        return None
    ys, xs = np.where(m)
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    W, H = m.shape[1], m.shape[0]
    rear, front, _ = P.detect_wheels(a)
    wb = front["gx"] - rear["gx"]
    bw, bh = x1 - x0, y1 - y0
    if wb <= 0 or bw <= 0:
        return None
    ratio = min(rear["R"], front["R"]) / max(rear["R"], front["R"])
    level = abs(rear["gy"] - front["gy"]) / wb
    cropped = (x0 <= 2) + (x1 >= W - 3) + (y1 >= H - 3) + (y0 <= 2)
    s = 0.0
    s += 1.5 * min(rear["fit"], front["fit"])           # arcs de pneus nets
    s += 1.5 * ratio                                    # roues de même taille (pas de perspective)
    s -= 6 * level                                      # points bas au même niveau
    s -= 0.6 * cropped                                  # moto coupée par le cadre
    s += 1.0 * (0.52 <= wb / bw <= 0.75)                # empattement cohérent avec la longueur
    s -= 1.2 * (bh / bw > 0.78)                         # pilote / vue de face ou de 3/4
    s += 0.3 * (bw / W)                                 # moto bien grande dans la photo
    # Sens : le point le plus haut (rétros, bulle, guidon) est côté roue avant.
    top_x = xs[ys == y0].mean()
    front_right = abs(top_x - front["gx"]) < abs(top_x - rear["gx"])
    return {"score": round(float(s), 3), "front_right": bool(front_right), "ratio": round(float(ratio), 2),
            "level": round(float(level), 3), "cropped": int(cropped), "fit": round(min(rear["fit"], front["fit"]), 2)}


slugs = sorted(d for d in os.listdir(src) if os.path.isdir(os.path.join(src, d)) and not d.startswith((".", "_"))
               and os.path.exists(os.path.join(src, d, "sources.json")))
for slug in slugs:
    if only and slug not in only:
        continue
    pj = os.path.join(out, slug + ".json")
    if os.path.exists(pj):
        continue
    meta = json.load(open(os.path.join(src, slug, "sources.json")))
    print("auto_pick", slug, flush=True)
    res = []
    for im in meta["images"]:
        p = os.path.join(src, slug, im["file"])
        cutp = os.path.join(out, "cut", slug + "-" + im["file"].replace(".jpg", ".png"))
        os.makedirs(os.path.dirname(cutp), exist_ok=True)
        try:
            cut = Image.open(cutp) if os.path.exists(cutp) else P.cutout(Image.open(p))
            if not os.path.exists(cutp):
                cut.save(cutp)
            sc = score(cut)
        except Exception as e:
            sc = None
        if sc:
            res.append({**im, **sc, "cut": cutp})
    res.sort(key=lambda r: -r["score"])
    json.dump({"slug": slug, "id": meta["id"], "ranked": res}, open(pj, "w"), ensure_ascii=False, indent=1)
    # planche : 3 meilleures, retournées si besoin pour voir le résultat final
    tiles = []
    for r in res[:3]:
        t = Image.open(os.path.join(src, slug, r["file"])).convert("RGB")
        if not r["front_right"]:
            t = t.transpose(Image.FLIP_LEFT_RIGHT)
        t.thumbnail((480, 320))
        canvas = Image.new("RGB", (480, 320), "white"); canvas.paste(t, ((480 - t.width) // 2, (320 - t.height) // 2))
        d = ImageDraw.Draw(canvas)
        d.rectangle([0, 0, 480, 30], fill=(20, 22, 26))
        d.text((6, 3), f'#{r["n"]} {r["score"]:.2f}{" MIROIR" if not r["front_right"] else ""}', fill="white", font=font)
        tiles.append(canvas)
    sheet = Image.new("RGB", (1440, 350), "white")
    ImageDraw.Draw(sheet).text((6, 326), slug, fill="black", font=font)
    for i, t in enumerate(tiles):
        sheet.paste(t, (i * 480, 0))
    sheet.save(os.path.join(out, slug + ".jpg"), quality=78)
    print(slug, [(r["n"], r["score"], "R" if r["front_right"] else "L") for r in res[:3]], flush=True)
