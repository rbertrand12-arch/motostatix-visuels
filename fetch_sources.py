"""Collecte des photos candidates (profil) pour un lot de motos.

Exécuté par GitHub Actions (accès internet) :
  python3 tools/visuels/fetch_sources.py tools/visuels/requests/lot01.json OUT_DIR

Pour chaque moto : recherche des pages du modèle sur les sites de référence
(URL fournies dans le lot, sinon recherche web), extraction des images de la
page, téléchargement des plus grandes (réduites à 1600 px, JPEG q88) et
écriture de OUT_DIR/<slug>/sources.json (provenance de chaque photo).
"""
import io, json, os, re, sys, time, unicodedata
from html import unescape
from urllib.parse import urljoin, quote_plus, urlparse, parse_qs, unquote

import requests
from PIL import Image

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
      "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8"}
# Espaces presse constructeurs (usage éditorial autorisé avec mention de la source), en priorité.
PRESS = {
    "BMW": "press.bmwgroup.com", "Ducati": "media.ducati.com", "KTM": "press.ktm.com",
    "Triumph": "media.triumphmotorcycles.co.uk", "Yamaha": "yamaha-motor.eu", "Honda": "hondanews.eu",
    "Kawasaki": "kawasaki.eu", "Suzuki": "suzuki-press.com",
}
SITES = list(PRESS.values()) + ["motoplanete.com", "lerepairedesmotards.com", "1000ps.com", "motorcyclespecs.co.za"]


OFFICIAL = ("ktm.com", "ducati.com", "honda.co.uk", "honda.fr", "powersports.honda.com", "yamaha-motor.eu",
            "triumphmotorcycles", "bmw-motorrad", "kawasaki", "suzuki", "husqvarna-motorcycles.com",
            "aprilia.com", "mvagusta.com", "harley-davidson.com", "indianmotorcycle", "royalenfield.com",
            "motoguzzi.com", "cfmoto", "benelli.com", "zeromotorcycles.com", "motomorini.eu", "qjmotor",
            "zontes", "kovemoto", "voge", "mash-motors", "brixton-motorcycles", "macbor", "niu.com", "supersoco")


def rights_of(url, page=None):
    host = urlparse(url).netloc
    if page and "azureedge.net" in host:  # CDN des sites KTM / Husqvarna : on juge par la page
        host = urlparse(page).netloc
    if any(p in host for p in PRESS.values()):
        return "presse_constructeur_editorial"
    if any(o in host for o in OFFICIAL):
        return "site_constructeur"
    return "site_tiers_a_verifier"
MAX_PER_MOTO = 10
MIN_W = 700
S = requests.Session()
S.headers.update(UA)


def norm(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def get(url, **kw):
    if "wikimedia.org" in url:
        kw["headers"] = {**kw.get("headers", {}), "User-Agent": "MotoStatixBot/1.0 (https://www.motostatix.com; rbertrand12-arch@users.noreply.github.com) python-requests"}
    for i in range(1):
        try:
            r = S.get(url, timeout=(6, 12), **kw)
            if r.status_code == 200:
                return r
        except requests.RequestException:
            pass
        time.sleep(1.5)
    return None


def search(query):
    """Recherche web sans clé (DuckDuckGo HTML puis Bing)."""
    urls = []
    r = get("https://html.duckduckgo.com/html/?q=" + quote_plus(query))
    if r:
        for m in re.finditer(r'href="//duckduckgo\.com/l/\?uddg=([^"&]+)', r.text):
            urls.append(unquote(m.group(1)))
        urls += re.findall(r'class="result__a" href="(https?://[^"]+)"', r.text)
    if not urls:
        r = get("https://www.bing.com/search?q=" + quote_plus(query))
        if r:
            urls += re.findall(r'<a href="(https?://[^"]+)" h="ID=SERP', r.text)
    out = []
    for u in urls:
        if any(s in urlparse(u).netloc for s in SITES) and u not in out:
            out.append(u)
    return out


_BRANDS = None


def motoplanete_pages(brand, model, year, base_override=None):
    """Retrouve la fiche motoplanete du modèle via la page marque/année (sans moteur de recherche)."""
    global _BRANDS
    if _BRANDS is None:
        _BRANDS = {}
        r = get("https://www.motoplanete.com/rechercher-marque.html")
        if r:
            for href, name in re.findall(r'href="([^"]*/constructeurs/constructeur/\d+/\d{4}/[^"]+\.php)"[^>]*>\s*(?:<[^>]+>\s*)*([^<]+)', r.text):
                _BRANDS.setdefault(norm(name), urljoin("https://www.motoplanete.com/", href))
            for href in re.findall(r'href="([^"]*/constructeurs/constructeur/\d+/\d{4}/([a-z0-9-]+)\.php)"', r.text):
                pass
            for full, slug in re.findall(r'(/constructeurs/constructeur/\d+/\d{4}/([a-z0-9-]+)\.php)', r.text):
                _BRANDS.setdefault(norm(slug), urljoin("https://www.motoplanete.com/", full))
    base = base_override or _BRANDS.get(norm(brand)) or _BRANDS.get(norm(brand).replace(" ", "-"))
    if not base:
        return []
    want = set(norm(model).replace(" ", ""))  # non utilisé, conservé pour lisibilité
    mt = [t for t in norm(model).split() if t]
    best = []
    for y in (year, year - 1, year + 1):
        r = get(re.sub(r"/\d{4}/", f"/{y}/", base))
        if not r:
            continue
        links = set(re.findall(r'href="((?:https://www\.motoplanete\.com)?/[a-z0-9-]+/\d+/([^"/]+)-(\d{4})/contact\.html)"', r.text, re.I))
        scored = []
        for href, name, ly in links:
            nt = norm(name.replace("-", " ")).split()
            joined_m, joined_n = "".join(mt), "".join(nt)
            score = (3 if joined_m == joined_n else 0) + sum(t in nt for t in mt) - 0.3 * len([t for t in nt if t not in mt]) + (1 if int(ly) == year else 0)
            if sum(t in nt for t in mt) >= max(1, len(mt) - 1) or joined_m == joined_n:
                scored.append((score, urljoin("https://www.motoplanete.com/", href)))
        scored.sort(reverse=True)
        best += [u for _, u in scored[:1]]
        if best:
            break
    return best


def bikewale_side_pages(url):
    """Galerie bikewale : pages des vues de profil droit (photo studio du constructeur)."""
    r = get(url)
    if not r:
        return []
    links = []
    for h in re.findall(r'href="([^"]*/images/[^"]*right-side-view[^"]*)"', r.text):
        u = urljoin("https://www.bikewale.com/", h)
        if u not in links:
            links.append(u)
    return links[:6]


_IDX = {}


def _site_models(site, brand_slug):
    """Liste des slugs de modèles d'une marque sur bikewale / zigwheels (mis en cache)."""
    key = (site, brand_slug)
    if key not in _IDX:
        slugs = set()
        base = f"https://www.{site}.com/{brand_slug}-bikes/"
        for u in (base, base + "discontinued/", base + "upcoming/"):
            r = get(u)
            if r:
                slugs |= set(re.findall(rf'/{re.escape(brand_slug)}-bikes/([a-z0-9-]+)/?["?#]', r.text))
        slugs -= {"discontinued", "upcoming", "images", "pictures", "price-in-india", "colours"}
        _IDX[key] = sorted(slugs)
    return _IDX[key]


def _best_slug(model, slugs):
    mt = [t for t in norm(model).split() if t]
    best, bs = None, 0
    for sl in slugs:
        st = sl.split("-")
        hit = sum(t in st for t in mt)
        nums = [t for t in mt if any(c.isdigit() for c in t)]
        if nums and not all(n in st for n in nums):
            continue
        score = hit - 0.3 * len([t for t in st if t not in mt])
        if hit and score > bs:
            best, bs = sl, score
    return best


def indian_gallery_pages(brand_slug, model):
    out = []
    sl = _best_slug(model, _site_models("bikewale", brand_slug))
    if sl:
        out += bikewale_side_pages(f"https://www.bikewale.com/{brand_slug}-bikes/{sl}/images/")
    sl = _best_slug(model, _site_models("zigwheels", brand_slug))
    if sl:
        r = get(f"https://www.zigwheels.com/{brand_slug}-bikes/{sl}/pictures")
        if r:
            for u in re.findall(r'https://media\.zigcdn\.com/[^"\' ]*right-side-view[^"\' ]*\.jpe?g', r.text):
                if not any(t in u.lower() for t in sl.split("-") if len(t) > 2 and not t.isdigit()):
                    continue  # image d'un autre modèle (bloc « modèles similaires »)
                big = re.sub(r"_\d+x\d+(\.jpe?g)$", r"\1", u)
                out.append("IMG:" + big)
    return out


def spec_site_pages(brand, model, year):
    """Pages de fiches techniques à URL prévisible (motorcyclespecs.co.za, totalmotorcycle.com)."""
    b = re.sub(r"[^a-z0-9]+", "_", brand.lower()).strip("_")
    m = re.sub(r"[^a-z0-9]+", "", model.lower())
    m_ = re.sub(r"[^a-z0-9]+", "_", model.lower()).strip("_")
    B = brand.replace(" ", "_")
    out = []
    for y in (year, year - 1, year + 1):
        yy = f"{y % 100:02d}"
        m1 = re.sub(r"[^a-z0-9]+", "", model.lower().split()[0]) if model.split() else m
        for mm in dict.fromkeys((m1, m, m_)):
            out.append(f"https://www.motorcyclespecs.co.za/model/{B}/{b}_{mm}_{yy}.html")
            out.append(f"https://www.motorcyclespecs.co.za/model/{B}/{b}_{mm}%20{yy}.htm")
    tb = re.sub(r"[^a-z0-9]+", "-", brand.lower()).strip("-")
    tm = re.sub(r"[^A-Za-z0-9]+", "", model)
    out.append(f"https://www.totalmotorcycle.com/motorcyclespecshandbook/{tb}/{year}-{tb}-{tm}/")
    return out


def page_images(url):
    r = get(url)
    if not r:
        return []
    html = r.text
    cands = []
    for m in re.finditer(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', html):
        cands.append(m.group(1))
    for m in re.finditer(r'(?:src|data-src|data-lazy|data-original|href)="([^"]+\.(?:jpe?g|webp|png)(?:\?[^"]*)?)"', html, re.I):
        cands.append(m.group(1))
    for m in re.finditer(r'srcset="([^"]+)"', html):
        for part in m.group(1).split(","):
            p = part.strip().split(" ")[0]
            if re.search(r"\.(jpe?g|webp|png)", p, re.I):
                cands.append(p)
    out = []
    for c in cands:
        c = urljoin(url, unescape(c))
        low = c.lower()
        if any(k in low for k in ("logo", "icon", "flag", "drapeau", "avatar", "banner", "pub", "sprite", "lazy_bike", "partenaire")):
            continue
        if c not in out:
            out.append(c)
    return out


def download(url, dest):
    r = get(url, headers={"Referer": "https://" + urlparse(url).netloc + "/"})
    if not r or len(r.content) < 15000:
        return None
    try:
        im = Image.open(io.BytesIO(r.content))
        im.load()
    except Exception:
        return None
    if im.width < MIN_W or im.width < im.height:  # profils = paysage
        return None
    if im.mode in ("RGBA", "LA", "P"):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, rgba)
    im = im.convert("RGB")
    if im.width > 1600:
        im = im.resize((1600, round(im.height * 1600 / im.width)), Image.LANCZOS)
    im.save(dest, "JPEG", quality=88)
    return {"w": im.width, "h": im.height}


def main(req_path, out_dir, start=0, count=10**6):
    lot = json.load(open(req_path))[int(start):int(start) + int(count)]
    os.makedirs(out_dir, exist_ok=True)
    summary = []
    for it in lot:
        slug = it["slug"]
        d = os.path.join(out_dir, slug)
        os.makedirs(d, exist_ok=True)
        pages = list(it.get("pages", []))
        if it.get("mp_base"):
            pages = motoplanete_pages(it["brand"], it.get("search_model", it["model"]), int(it["year"]), it["mp_base"]) + pages
        elif not any("motoplanete" in p for p in pages) and not it.get("no_mp"):
            pages += motoplanete_pages(it["brand"], it.get("search_model", it["model"]), int(it["year"]))
        if it.get("spec_sites"):
            pages += spec_site_pages(it["brand"], it.get("search_model", it["model"]), int(it["year"]))
        if (not pages and not it.get("images")) or it.get("search"):
            q = f'{it["brand"]} {it.get("search_model", it["model"])} {it["year"]}'
            press = PRESS.get(it["brand"])
            order = ([press] if press else []) + ["1000ps.com", "motoplanete.com", "lerepairedesmotards.com"]
            found = []
            for site in order:
                found += [p for p in search(f"{q} site:{site}") if p not in pages and p not in found][:2]
                time.sleep(1)
            pages = found + pages
        tokens = [t for t in norm(it["model"]).split() if len(t) > 1]
        got = []
        seen = set()
        t0 = time.time()
        # images directes fournies dans la demande (photos constructeur déjà repérées)
        for im in it.get("images", []):
            u, p = (im["url"], im.get("page", im["url"])) if isinstance(im, dict) else (im, im)
            if u in seen or len(got) >= MAX_PER_MOTO:
                continue
            seen.add(u)
            n = len(got) + 1
            meta = download(u, os.path.join(d, f"{n:02d}.jpg"))
            if meta:
                got.append({"n": n, "file": f"{n:02d}.jpg", "url": u, "page": p, "rights": rights_of(p), **meta})
        if it.get("bw_brand"):
            pages = indian_gallery_pages(it["bw_brand"], it.get("search_model", it["model"])) + pages
        for p in [q for q in pages if q.startswith("IMG:")]:
            u = p[4:]
            if u in seen or len(got) >= MAX_PER_MOTO:
                continue
            seen.add(u)
            n = len(got) + 1
            meta = download(u, os.path.join(d, f"{n:02d}.jpg"))
            if meta:
                got.append({"n": n, "file": f"{n:02d}.jpg", "url": u, "page": u, "rights": rights_of(u), **meta})
        pages = [q for q in pages if not q.startswith("IMG:")]
        exp = []
        for p in pages:
            if "bikewale.com" in p and p.rstrip("/").endswith("/images"):
                exp += bikewale_side_pages(p)
            else:
                exp.append(p)
        pages = exp
        for p in pages[:24]:
            if time.time() - t0 > 75:
                break
            imgs = page_images(p)
            # images dont l'URL cite le modèle d'abord
            imgs.sort(key=lambda u: -(sum(t in norm(unquote(u)) for t in tokens)
                                       + 3 * bool(re.search(r"profil|side|lateral|seitlich|\bdx\b|right", u, re.I))))
            for u in imgs:
                if len(got) >= MAX_PER_MOTO or time.time() - t0 > 90:
                    break
                if u in seen:
                    continue
                seen.add(u)
                n = len(got) + 1
                meta = download(u, os.path.join(d, f"{n:02d}.jpg"))
                if meta:
                    got.append({"n": n, "file": f"{n:02d}.jpg", "url": u, "page": p, "rights": rights_of(p), **meta})
            time.sleep(0.8)
        json.dump({"slug": slug, "id": it["id"], "pages": pages, "images": got}, open(os.path.join(d, "sources.json"), "w"), ensure_ascii=False, indent=1)
        summary.append({"slug": slug, "pages": len(pages), "images": len(got)})
        print(slug, len(pages), "pages", len(got), "images", flush=True)
    json.dump(summary, open(os.path.join(out_dir, "summary.json"), "w"), indent=1)


if __name__ == "__main__":
    main(*sys.argv[1:])
