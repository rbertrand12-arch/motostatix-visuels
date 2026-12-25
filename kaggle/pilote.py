#!/usr/bin/env python3
"""Pilote Kaggle depuis GitHub Actions : lance le notebook, récupère les vues générées et le journal.

Identifiants lus dans l'environnement (secrets GitHub) : KAGGLE_USERNAME + KAGGLE_KEY
(ou KAGGLE_API_TOKEN pour les jetons récents). Rien n'est écrit sur disque ni affiché.
"""
import json, os, shutil, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KDIR = ROOT / "kaggle"
ETAT = KDIR / "etat.json"
LOGS = KDIR / "logs"
EVENT = os.environ.get("GITHUB_EVENT_NAME", "")
USER = os.environ.get("KAGGLE_USERNAME", "").strip()
SLUG = f"{USER}/motostatix-profils"


def sh(cmd, check=False):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    out = (r.stdout + r.stderr).strip()
    if check and r.returncode:
        raise SystemExit(f"échec : {cmd.split()[0:3]} → {out[-500:]}")
    return r.returncode, out


def etat():
    return json.loads(ETAT.read_text()) if ETAT.exists() else {}


def save_etat(e, msg):
    ETAT.write_text(json.dumps(e, indent=1, ensure_ascii=False) + "\n")
    commit_main(msg)


def commit_main(msg):
    LOGS.mkdir(exist_ok=True); (LOGS / ".keep").touch()
    sh(f'cd {ROOT} && git add -A kaggle/etat.json kaggle/logs && git commit -q -m "{msg}" '
       f'&& (git pull -q --rebase origin main || true) && git push -q origin HEAD:main')


def status():
    code, out = sh(f"kaggle kernels status {SLUG}")
    print("statut Kaggle :", out[-300:])
    low = out.lower()
    if code or "not found" in low or "404" in low:
        return "absent"
    for s in ("running", "queued", "complete", "error", "cancel"):
        if s in low:
            return s
    return "inconnu"


def push():
    d = Path("/tmp/kpush"); shutil.rmtree(d, ignore_errors=True); d.mkdir()
    shutil.copy(KDIR / "kernel" / "generer.ipynb", d / "generer.ipynb")
    meta = {"id": SLUG, "title": "motostatix-profils", "code_file": "generer.ipynb", "language": "python",
            "kernel_type": "notebook", "is_private": True, "enable_gpu": True, "enable_internet": True,
            "machine_shape": "NvidiaTeslaT4", "dataset_sources": [], "competition_sources": [],
            "kernel_sources": [], "model_sources": []}
    (d / "kernel-metadata.json").write_text(json.dumps(meta, indent=1))
    _, hlp = sh("kaggle kernels push --help")
    acc = " --accelerator NvidiaTeslaT4" if "--accelerator" in hlp else ""
    code, out = sh(f"kaggle kernels push -p {d}{acc}")
    print("lancement :", out[-600:])
    if code or "error" in out.lower() and "successfully" not in out.lower():
        raise SystemExit("le lancement Kaggle a échoué (voir ci-dessus)")


def harvest(st):
    d = Path("/tmp/kout"); shutil.rmtree(d, ignore_errors=True); d.mkdir()
    code, out = sh(f"kaggle kernels output {SLUG} -p {d}")
    print("récupération :", out[-400:])
    LOGS.mkdir(exist_ok=True)
    logs = sorted(d.glob("*.log"))
    if logs:
        raw = logs[0].read_text(errors="replace")
        try:   # journal Kaggle = liste JSON {stream_name, time, data}
            raw = "".join(x.get("data", "") for x in json.loads(raw))
        except Exception:
            pass
        (LOGS / "dernier.log").write_text(raw[-200_000:])
        print("----- fin du journal Kaggle -----\n" + raw[-6000:])
    n = 0
    gen = d / "gen"
    for lotdir in sorted(gen.iterdir()) if gen.is_dir() else []:
        slugs = [p for p in lotdir.iterdir() if (p / "sources.json").exists()]
        if not slugs:
            continue
        w = Path(f"/tmp/b_{lotdir.name}"); shutil.rmtree(w, ignore_errors=True)
        sh(f"git clone -q --depth 1 -b visuels-sources/{lotdir.name} "
           f"https://x-access-token:{os.environ['GH_PUSH']}@github.com/{os.environ['GITHUB_REPOSITORY']}.git {w}", check=True)
        for s in slugs:
            dst = w / "_gen_src" / s.name
            shutil.rmtree(dst, ignore_errors=True); shutil.copytree(s, dst); n += 1
        sh(f'cd {w} && git config user.name motostatix-bot && git config user.email bot@users.noreply.github.com '
           f'&& git add -A _gen_src && git commit -q -m "Kaggle : {len(slugs)} vues générées ({lotdir.name})" '
           f'&& git push -q origin HEAD:visuels-sources/{lotdir.name}', check=True)
        print(lotdir.name, len(slugs), "modèles générés versés")
    return n


def main():
    if not USER or not (os.environ.get("KAGGLE_KEY") or os.environ.get("KAGGLE_API_TOKEN")):
        print("Identifiants Kaggle absents (secrets KAGGLE_USERNAME / KAGGLE_KEY) : rien à faire."); return
    e = etat()
    st = status()
    if st in ("running", "queued"):
        print("Le notebook tourne encore."); return
    if st in ("complete", "error", "cancel") and not e.get("recolte", False):
        n = harvest(st)
        e.update(recolte=True, dernier_statut=st, dernier_bilan=n, fin=time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()))
        save_etat(e, f"Kaggle : session terminée ({st}, {n} modèles)")
        if st != "complete":
            print("Session en erreur : relance seulement après correction du code."); return
        if n == 0:
            print("Aucune vue produite : pas de relance automatique."); return
    elif st == "error" and EVENT != "push":
        print("Dernière session en erreur, en attente d'une correction."); return
    if EVENT != "push" and (st not in ("complete", "absent") or e.get("dernier_bilan") == 0):
        return
    if (KDIR / "pause").exists():
        print("Pilote en pause (fichier kaggle/pause) : pas de nouvelle session."); return
    push()
    e.update(recolte=False, lance=time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()))
    save_etat(e, "Kaggle : nouvelle session lancée")


if __name__ == "__main__":
    main()
