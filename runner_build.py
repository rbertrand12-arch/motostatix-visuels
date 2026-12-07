"""Traitement complet d'un lot sur le runner GitHub (détourage, classement, cadrage).
python3 runner_build.py REQUEST_JSON SOURCES_DIR WORK_DIR AUTO_OUT_DIR [K]
- SOURCES_DIR : sortie de fetch_sources.py (un dossier par slug)
- WORK_DIR    : dossier de travail (détourages, classements), non publié
- AUTO_OUT_DIR: candidats finaux au cadrage standard (webp + json), publiés
Les modèles déjà traités sont ignorés : le script peut être relancé après chaque tranche."""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import process as P  # noqa: E402

req, src, work, out = sys.argv[1:5]
K = int(sys.argv[5]) if len(sys.argv) > 5 else 6
picks = os.path.join(work, "picks")
os.makedirs(picks, exist_ok=True)
os.makedirs(out, exist_ok=True)
items = {r["slug"]: r for r in json.load(open(req))}

subprocess.run([sys.executable, os.path.join(HERE, "auto_pick.py"), src, picks], check=False,
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def ok(m):
    p = m["pixel_points"]
    return (not m["warnings"] and abs(p["frontAxle"]["x"] - 1262.6) < 15 and abs(p["rearAxle"]["x"] - 301.1) < 15
            and abs(p["frontGround"]["y"] - 945) < 10 and abs(p["rearGround"]["y"] - 945) < 10)


done_mark = os.path.join(work, "built")
os.makedirs(done_mark, exist_ok=True)
for f in sorted(os.listdir(picks)):
    if not f.endswith(".json"):
        continue
    slug = f[:-5]
    if slug not in items or os.path.exists(os.path.join(done_mark, slug)):
        continue
    it = items[slug]
    ranked = json.load(open(os.path.join(picks, f)))["ranked"][:K]
    for r in ranked:
        for left in ([0, 1] if r.get("front_right") is None else [0 if r.get("front_right") else 1]):
            tag = f"{slug}--n{r['n']}"
            try:
                m = P.run(r["cut"], out, tag, it["id"], it["category"], flip=bool(left), already_cut=True)
            except Exception:
                continue
            if not ok(m):
                for ext in (".webp", ".json"):
                    try:
                        os.remove(os.path.join(out, tag + ext))
                    except OSError:
                        pass
                continue
            m.update({"slug": slug, "n": r["n"], "label": f"{it['brand']} {it['model']} ({it['year']})",
                      "source_url": r["url"], "source_page": r["page"], "rights": r["rights"], "mirrored": bool(left),
                      "score": r.get("score"), "ratio": r.get("ratio")})
            json.dump(m, open(os.path.join(out, tag + ".json"), "w"), ensure_ascii=False, indent=1)
    # Aucune vraie vue de profil exploitable : redressement des meilleures vues de 3/4.
    if not any(x.startswith(slug + "--") and x.endswith(".webp") for x in os.listdir(out)):
        from rectify import rectify
        from PIL import Image
        for r in [x for x in ranked if (x.get("ratio") or 1) < 0.9][:3]:
            try:
                im, info = rectify(Image.open(r["cut"]))
            except Exception:
                continue
            if im is None:
                continue
            rp = r["cut"].replace(".png", "-rect.png")
            im.save(rp)
            tag = f"{slug}--r{r['n']}"
            for left in ([0, 1] if r.get("front_right") is None else [0 if r.get("front_right") else 1]):
                try:
                    m = P.run(rp, out, tag, it["id"], it["category"], flip=bool(left), already_cut=True)
                except Exception:
                    continue
                if not ok(m):
                    for ext in (".webp", ".json"):
                        try:
                            os.remove(os.path.join(out, tag + ext))
                        except OSError:
                            pass
                    continue
                m.update({"slug": slug, "n": r["n"], "label": f"{it['brand']} {it['model']} ({it['year']}) — redressée depuis une vue 3/4",
                          "source_url": r["url"], "source_page": r["page"], "rights": r["rights"], "mirrored": bool(left),
                          "rectified_from_3q": True, "rectify": info, "score": r.get("score"), "ratio": r.get("ratio")})
                json.dump(m, open(os.path.join(out, tag + ".json"), "w"), ensure_ascii=False, indent=1)
                break
    open(os.path.join(done_mark, slug), "w").close()
