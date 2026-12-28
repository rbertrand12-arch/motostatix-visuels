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

ONE = None
if "--one" in sys.argv:
    i = sys.argv.index("--one"); ONE = sys.argv[i + 1]; del sys.argv[i:i + 2]
req, src, work, out = sys.argv[1:5]
K = int(sys.argv[5]) if len(sys.argv) > 5 else 6
picks = os.path.join(work, "picks")
os.makedirs(picks, exist_ok=True)
os.makedirs(out, exist_ok=True)
items = {r["slug"]: r for r in json.load(open(req))}

if ONE is None:
  # Les très grandes photos font tomber le runner (mémoire) : on les réduit avant le détourage.
  from PIL import Image as _I  # noqa: E402
  import glob as _g  # noqa: E402
  for _p in _g.glob(os.path.join(src, "*", "*.jpg")):
      try:
          with _I.open(_p) as _im:
              if max(_im.size) <= 2400:
                  continue
              _im.draft("RGB", (2400, 2400))
              _im = _im.convert("RGB")
              _im.thumbnail((2400, 2400))
              _im.save(_p, quality=92)
      except Exception:
          try:
              os.remove(_p)
          except OSError:
              pass
  subprocess.run([sys.executable, os.path.join(HERE, "auto_pick.py"), src, picks], check=False,
                 stderr=subprocess.DEVNULL)


def ok(m):
    p = m["pixel_points"]
    # Les deux roues posées au sol et un empattement plausible. On tolère un décalage horizontal des
    # axes (garde-boue arrière long, sacoches…), le placement fin des points se fait au contrôle.
    wb = p["frontAxle"]["x"] - p["rearAxle"]["x"]
    return (not m["warnings"] and abs(p["frontAxle"]["x"] - 1262.6) < 110 and abs(p["rearAxle"]["x"] - 301.1) < 110
            and 780 < wb < 1000 and abs(p["frontGround"]["y"] - 945) < 10 and abs(p["rearGround"]["y"] - 945) < 10
            and abs(p["frontAxle"]["y"] - p["rearAxle"]["y"]) < 45)


done_mark = os.path.join(work, "built")
os.makedirs(done_mark, exist_ok=True)
for f in sorted(os.listdir(picks)):
    if not f.endswith(".json"):
        continue
    slug = f[:-5]
    if slug not in items or os.path.exists(os.path.join(done_mark, slug)):
        continue
    if ONE is None:
        # Chaque modèle est traité dans un processus séparé, limité en mémoire et en temps :
        # une photo qui fait exploser la mémoire ne fait plus tomber tout le lot.
        import resource
        def _lim():
            resource.setrlimit(resource.RLIMIT_AS, (6 << 30, 6 << 30))
        try:
            rc = subprocess.run([sys.executable, os.path.abspath(__file__), req, src, work, out, str(K), "--one", slug],
                                timeout=300, preexec_fn=_lim).returncode
        except subprocess.TimeoutExpired:
            rc = "timeout"
        if rc != 0:
            print("modèle ignoré (", rc, ")", slug, flush=True)
            open(os.path.join(done_mark, slug), "w").close()
        continue
    if slug != ONE:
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
            if not ok(m) and not it.get("fourni"):   # photos fournies par l'utilisateur : gardées, contrôle visuel ensuite
                for ext in (".webp", ".json"):
                    try:
                        os.remove(os.path.join(out, tag + ext))
                    except OSError:
                        pass
                continue
            m.update({"slug": slug, "n": r["n"], "label": f"{it['brand']} {it['model']} ({it['year']})",
                      "source_url": r["url"], "source_page": r["page"], "rights": r["rights"], "mirrored": bool(left),
                      "score": r.get("score"), "ratio": r.get("ratio")})
            if r.get("generated"):
                m["generated"] = True
                m["label"] += " — visuel généré"
            json.dump(m, open(os.path.join(out, tag + ".json"), "w"), ensure_ascii=False, indent=1)
    # Aucune vraie vue de profil exploitable : on note le modèle pour une génération IA
    # ultérieure (le redressement géométrique des vues 3/4 est abandonné).
    if not any(x.startswith(slug + "--") and x.endswith(".webp") for x in os.listdir(out)):
        best = [{"n": x["n"], "url": x["url"], "page": x["page"], "ratio": x.get("ratio"), "score": x.get("score")}
                for x in ranked[:3]]
        json.dump({"id": it["id"], "slug": slug, "label": f"{it['brand']} {it['model']} ({it['year']})", "refs": best},
                  open(os.path.join(out, slug + ".a-generer.json"), "w"), ensure_ascii=False, indent=1)
    open(os.path.join(done_mark, slug), "w").close()
