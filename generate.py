"""Génération IA de vues de profil pour les modèles sans vraie photo de profil.
python3 generate.py SOURCES_DIR GEN_DIR [MAX]
- SOURCES_DIR : branche visuels-sources/<lot> extraite (dossiers <slug>/ + _auto/<slug>.a-generer.json)
- GEN_DIR     : sources générées, au format de fetch_sources.py (GEN_DIR/<slug>/sources.json)
Outil gratuit : Space Hugging Face « Qwen-Image-Edit-Angles » (Qwen-Image-Edit-2509 + LoRA angles),
appelé avec gradio_client et le jeton HF_TOKEN. S'arrête proprement quand le quota GPU du jour est atteint.
Chaque image produite est marquée generated=True : elle sera présentée comme « visuel généré »."""
import glob, json, os, shutil, sys

from gradio_client import Client, handle_file

SPACE = os.environ.get("HF_SPACE", "linoyts/Qwen-Image-Edit-Angles")
src, gen = sys.argv[1:3]
MAX = int(sys.argv[3]) if len(sys.argv) > 3 else 10**6
os.makedirs(gen, exist_ok=True)

todo = []
for f in sorted(glob.glob(os.path.join(src, "_auto", "*.a-generer.json"))):
    g = json.load(open(f))
    if g.get("refs") and not os.path.exists(os.path.join(gen, g["slug"], "sources.json")):
        todo.append(g)
print(len(todo), "modèles à générer", flush=True)
if not todo:
    sys.exit(0)

tok = os.environ.get("HF_TOKEN") or None
try:
    client = Client(SPACE, token=tok, verbose=False)
except TypeError:
    client = Client(SPACE, hf_token=tok, verbose=False)


def out_path(res):
    r = res[0] if isinstance(res, (list, tuple)) else res
    if isinstance(r, dict):
        r = r.get("path") or r.get("value") or r.get("url")
    return r


done = 0
for g in todo[:MAX]:
    slug = g["slug"]
    ref = g["refs"][0]
    srcimg = os.path.join(src, slug, f"{ref['n']:02d}.jpg")
    if not os.path.exists(srcimg):
        continue
    d = os.path.join(gen, slug)
    os.makedirs(d, exist_ok=True)
    got, stop = [], False
    # Le sens de la vue 3/4 est inconnu : on tourne la caméra dans les deux sens,
    # le contrôle géométrique de runner_build.py ne garde que la vraie vue de profil.
    for k, deg in enumerate((45, -45), 1):
        try:
            res = client.predict(image=handle_file(srcimg), rotate_deg=deg, move_forward=0, vertical_tilt=0,
                                 wideangle=False, seed=0, randomize_seed=True, true_guidance_scale=1.0,
                                 num_inference_steps=4, height=None, width=None, prev_output=None,
                                 api_name="/infer_edit_camera_angles")
        except Exception as e:
            msg = str(e)
            print(slug, deg, "ÉCHEC", msg[:200], flush=True)
            if "quota" in msg.lower() or "exceeded" in msg.lower():
                stop = True
                break
            continue
        p = out_path(res)
        if p and os.path.exists(p):
            fn = f"{k:02d}.jpg"
            from PIL import Image
            Image.open(p).convert("RGB").save(os.path.join(d, fn), quality=95)
            got.append({"n": k, "file": fn, "url": ref["url"], "page": ref["page"],
                        "rights": "visuel généré (IA) à partir de la photo source", "generated": True,
                        "rotate_deg": deg})
    if got and not stop:
        json.dump({"slug": slug, "id": g["id"], "pages": [ref["page"]], "images": got, "generated": True},
                  open(os.path.join(d, "sources.json"), "w"), ensure_ascii=False, indent=1)
        done += 1
        print(slug, "ok", len(got), "images", flush=True)
    elif not got:
        shutil.rmtree(d, ignore_errors=True)
    if stop:
        shutil.rmtree(d, ignore_errors=True)
        print("Quota GPU du jour atteint : reprise au prochain passage.", flush=True)
        break
print(done, "modèles générés", flush=True)
