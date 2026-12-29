"""Ajoute aux demandes marquées "ext": true les photos de profil trouvées sur
motonomics.com (simulateur, photos de profil sans pilote) et motorcycle-specs.net.
Usage : python3 external_sources.py requests/lotNN.json   (réécrit le fichier sur place)
Les modèles pour lesquels rien n'est trouvé sont retirés de la demande."""
import html, json, re, sys, time, unicodedata
import requests

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
S = requests.Session(); S.headers.update(UA)


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def compact(s):
    return norm(s).replace(" ", "")


def digits(s):
    return set(re.findall(r"\d+", norm(s)))


def same_brand(a, b):
    a, b = compact(a), compact(b)
    return a == b or (min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a)))


def same_model(cat, other):
    a, b = compact(cat), compact(other)
    if not a or not b:
        return False
    if a == b:
        return 3
    if digits(cat) != digits(other):
        return False
    # variante de finition seulement (ABS, SE, DCT…) : même moto, même profil
    TRIM = {"abs", "se", "sp", "dct", "lams", "a2", "edition", "special", "limited", "es", "std", "standard", "base"}
    long_, short = (a, b) if len(a) >= len(b) else (b, a)
    if len(short) >= 3 and long_.startswith(short):
        rest = long_[len(short):]
        if rest in TRIM or all(t in TRIM for t in re.findall(r"[a-z]+", rest)) and not re.search(r"\d", rest):
            if rest in TRIM:
                return 2
    ta, tb = set(norm(cat).split()), set(norm(other).split())
    extra = (ta - tb) | (tb - ta)
    if ta and tb and (ta <= tb or tb <= ta) and extra <= TRIM:
        return 1
    return False


# ---------- motonomics ----------
_MN = None


def motonomics():
    global _MN
    if _MN is None:
        try:
            r = S.post("https://motonomics.com/php/getBikes.php",
                       data={"herstellerId": 0, "modellName": "", "baujahr": "", "sort": "hersteller",
                             "sortDir": "ASC", "limit": 100000}, timeout=30)
            _MN = json.loads(r.text)[0]
        except Exception as e:
            print("motonomics indisponible", e, flush=True)
            _MN = []
    return _MN


def mn_images(brand, model, year):
    best = []
    for b in motonomics():
        if not same_brand(brand, (b.get("Hersteller") or "").strip()):
            continue
        sc = same_model(model, b.get("Modell", ""))
        if not sc:
            continue
        y0 = int(b.get("BaujahrStart") or 0)
        y1 = int(b.get("BaujahrEnde") or 2027)
        if y1 < y0:
            y1 = 2027
        if year and not (y0 - 1 <= year <= y1 + 1):
            continue
        u = "https://motonomics.com/img/bikes/" + requests.utils.quote(b["Datei"])
        best.append((sc, -abs((year or y0) - y0), u))
    best.sort(reverse=True)
    return [{"url": u, "page": "https://motonomics.com/simulator.php"} for _, _, u in best[:2]]


# ---------- motorcycle-specs.net ----------
_MAKES = {}


def ms_make_models(brand):
    slug = re.sub(r"[^a-z0-9]+", "-", norm(brand)).strip("-")
    if slug in _MAKES:
        return slug, _MAKES[slug]
    links = set()
    try:
        r = S.get(f"https://www.motorcycle-specs.net/make/{slug}", timeout=30)
        if r.ok:
            links = set(re.findall(rf'/make/{re.escape(slug)}/([a-z0-9\-]+)', r.text))
        time.sleep(0.5)
    except Exception:
        pass
    _MAKES[slug] = links
    return slug, links


def ms_images(brand, model, year):
    slug, models = ms_make_models(brand)
    cands = sorted(((same_model(model, m.replace("-", " ")), m) for m in models), reverse=True)
    out = []
    for sc, m in cands[:2]:
        if not sc:
            break
        years = [year] if year else []
        try:
            r = S.get(f"https://www.motorcycle-specs.net/make/{slug}/{m}", timeout=30)
            ys = sorted({int(y) for y in re.findall(rf'/make/{re.escape(slug)}/{re.escape(m)}/(\d{{4}})', r.text)})
            if ys:
                years += sorted(ys, key=lambda y: abs(y - (year or y)))[:2]
            time.sleep(0.5)
        except Exception:
            pass
        for y in dict.fromkeys(years):
            page = f"https://www.motorcycle-specs.net/make/{slug}/{m}/{y}"
            try:
                r = S.get(page, timeout=30)
                if not r.ok:
                    continue
                ims = re.findall(r'(?:https://www\.motorcycle-specs\.net)?/SpecImages/(\d{4}-[a-z0-9\-]+-lg\.webp)', r.text)
                key = f"{y}-{slug}-{m}"
                ims = [i for i in dict.fromkeys(ims) if i.startswith(key)]
                if ims:
                    out.append({"url": "https://www.motorcycle-specs.net/SpecImages/" + ims[0], "page": page})
                    break
                time.sleep(0.5)
            except Exception:
                continue
        if out:
            break
    return out


# ---------- Wikimedia Commons ----------
CS = requests.Session()
CS.headers.update({"User-Agent": "MotoStatixBot/1.0 (https://www.motostatix.com; rbertrand12-arch@users.noreply.github.com) python-requests"})


def commons_images(brand, model, year, n=6):
    pages = []
    for k in range(5):
        try:
            time.sleep(1 + 6 * k)
            r = CS.get("https://commons.wikimedia.org/w/api.php", params={
                "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
                "gsrsearch": f'intitle:"{norm(model)}" {norm(brand)} filetype:bitmap', "gsrlimit": 40,
                "prop": "imageinfo", "iiprop": "url|size|mime", "iiurlwidth": 2000}, timeout=30)
            if r.status_code != 200 or not r.text.startswith("{"):
                print("commons HTTP", r.status_code, r.text[:120].replace("\n", " "), flush=True); continue
            js = r.json()
            if "error" in js:
                print("commons", str(js["error"])[:100], flush=True); continue
            pages = list((js.get("query") or {}).get("pages", {}).values())
            print("commons", len(pages), flush=True)
            break
        except Exception as e:
            print("commons", e, flush=True)
    out = []
    for pg in pages:
        t = pg.get("title", ""); ii = (pg.get("imageinfo") or [{}])[0]
        if ii.get("mime") not in ("image/jpeg", "image/png", "image/webp") or (ii.get("width") or 0) < 800:
            continue
        tn = norm(t)
        if not same_brand(brand, tn.split()[0] if tn.split() else "") and compact(brand) not in compact(t):
            continue
        if not all(d in digits(t) for d in digits(model)):
            continue
        sc = 0
        if year and str(year) in t: sc += 3
        ys = [int(y) for y in re.findall(r"(?<!\d)(19[5-9]\d|20[0-2]\d)(?!\d)", t)]
        if year and ys and min(abs(y - year) for y in ys) > 3: continue
        if re.search(r"side|profil|seite|lato|right|left|droite|gauche|lateral", t, re.I): sc += 2
        if re.search(r"engine|motor|dash|cockpit|detail|tank|logo|wheel|seat|exhaust|rear view|front view|museum", t, re.I): sc -= 3
        out.append((sc, ii.get("thumburl") or ii["url"], ii.get("descriptionurl") or ""))
    out.sort(key=lambda x: -x[0])
    return [{"url": u, "page": pg} for sc, u, pg in out[:n] if sc > -2]


def _wm_get(url, params):
    for k in range(5):
        try:
            time.sleep(1 + 6 * k)
            r = CS.get(url, params=params, timeout=30)
            if r.status_code != 200 or not r.text.startswith("{"):
                continue
            js = r.json()
            if "error" in js:
                continue
            return js
        except Exception:
            pass
    return {}


def _ok_title(t, brand, model, year):
    if compact(brand)[:4] not in compact(t):
        return False
    if not all(d in digits(t) for d in digits(model)):
        return False
    ys = [int(y) for y in re.findall(r"(?<!\d)(19[5-9]\d|20[0-2]\d)(?!\d)", t)]
    return not (year and ys and min(abs(y - year) for y in ys) > 4)


def wiki_images(brand, model, year, n=6):
    """Photo principale des articles Wikipédia (souvent un profil) + recherche Commons élargie."""
    out = []
    for lang in ("en", "fr", "de", "it"):
        js = _wm_get(f"https://{lang}.wikipedia.org/w/api.php", {
            "action": "query", "format": "json", "generator": "search", "gsrsearch": f"{brand} {model}",
            "gsrlimit": 3, "prop": "pageimages", "piprop": "original"})
        for pg in (js.get("query") or {}).get("pages", {}).values():
            o = pg.get("original") or {}
            t = pg.get("title", "")
            if not o.get("source") or (o.get("width") or 0) < 800 or (o.get("width") or 0) < (o.get("height") or 0):
                continue
            if not _ok_title(t, brand, model, 0) or not any(tok in compact(t) for tok in norm(model).split() if len(tok) >= 2):
                continue
            out.append((1, o["source"], f"https://{lang}.wikipedia.org/wiki/" + t.replace(" ", "_")))
    js = _wm_get("https://commons.wikimedia.org/w/api.php", {
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
        "gsrsearch": f'"{norm(brand)} {norm(model)}"', "gsrlimit": 40,
        "prop": "imageinfo", "iiprop": "url|size|mime", "iiurlwidth": 2000})
    for pg in (js.get("query") or {}).get("pages", {}).values():
        t = pg.get("title", ""); ii = (pg.get("imageinfo") or [{}])[0]
        if ii.get("mime") not in ("image/jpeg", "image/png", "image/webp") or (ii.get("width") or 0) < 800:
            continue
        if not _ok_title(t, brand, model, year):
            continue
        sc = 0
        if re.search(r"side|profil|seite|lato|right|left|droite|gauche|lateral", t, re.I): sc += 2
        if re.search(r"engine|motor |dash|cockpit|detail|tank|logo|wheel|seat|exhaust|rear|front|museum", t, re.I): sc -= 3
        out.append((sc, ii.get("thumburl") or ii["url"], ii.get("descriptionurl") or ""))
    seen, res = set(), []
    for sc, u, pg in sorted(out, key=lambda x: -x[0]):
        if u in seen or sc <= -2:
            continue
        seen.add(u); res.append({"url": u, "page": pg})
    print("wiki", len(res), flush=True)
    return res[:n]


# ---------- bikez.com ----------
def bikez_images(brand, model, year, n=4):
    def slug(x):
        return re.sub(r"[^a-z0-9]+", "_", norm(x)).strip("_")
    out, page_ok = [], None
    for y in ([year, year + 1, year - 1, year + 2, year - 2] if year else [0]):
        url = f"https://bikez.com/motorcycles/{slug(brand)}_{slug(model)}_{y}.php"
        try:
            r = S.get(url, timeout=30); time.sleep(0.7)
        except Exception:
            continue
        if r.status_code != 200 or "/pictures/" not in r.text:
            continue
        links = re.findall(r'(?:href|src)=["\']([^"\']*/pictures/[^"\']+\.(?:jpg|jpeg|webp|png))', r.text, re.I)
        full = [l for l in links if "thumb" not in l.lower() and "/small/" not in l.lower()] or links
        for l in dict.fromkeys(full):
            u = l if l.startswith("http") else "https://bikez.com" + ("" if l.startswith("/") else "/") + l.lstrip("./")
            out.append({"url": u, "page": url})
        page_ok = url
        if out:
            break
    print("bikez", len(out), page_ok, [o["url"] for o in out[:3]], flush=True)
    return out[:n]


# ---------- Recherche d'images (Bing Images) ----------
_BAD = re.compile(r"alamy|shutterstock|istock|gettyimages|dreamstime|depositphotos|123rf|ebay|aliexpress|amazon|etsy|pinterest|pinimg|"
                  r"brochure|catalog(?!ue-moto)|cmsnl|fairing|\bseat\b|poster|toy|diecast|maisto|lego|sticker|decal|manual|helmet|casque|exhaust-only|spare|parts|wallpaper|vector|drawing|blueprint", re.I)
_SIDE = re.compile(r"profil|side|seiten|lateral|laterale|rechts|right|studio|rhs", re.I)
_BLOCK = [0]
PACE = 3.0


def _bing(q, lang):
    if _BLOCK[0] >= 6:
        return []
    r = _bing1(q, lang)
    if not r and _BLOCK[0] in (2, 4):
        time.sleep(120)
        r = _bing1(q, lang)
    return r


def _bing1(q, lang):
    try:
        r = S.get("https://www.bing.com/images/search", params={"q": q, "form": "HDRSC2", "first": 1,
                  "qft": "+filterui:imagesize-large+filterui:aspect-wide"},
                  headers={"Accept-Language": lang}, timeout=30)
    except Exception as e:
        print("bing", e, flush=True); return []
    out = []
    for m in re.findall(r'class="iusc"[^>]*? m="([^"]+)"', r.text):
        try:
            j = json.loads(html.unescape(m))
        except Exception:
            continue
        if j.get("murl"):
            out.append((j["murl"], j.get("purl", ""), re.sub(r"[\ue000\ue001]", "", j.get("t", ""))))
    if not out:
        _BLOCK[0] += 1
        print("bing vide", r.status_code, len(r.text), "titre:", re.findall(r"<title>(.*?)</title>", r.text)[:1],
              "controle:", bool(re.search(r"captcha|unusual traffic|challenge|verify you are", r.text, re.I)),
              "murl:", r.text.count("murl"), "iusc:", r.text.count("iusc"), re.sub(r"<[^>]+>|\\s+", " ", re.sub(r"(?s)<(script|style).*?</\\1>", "", r.text))[:400], flush=True)
    else:
        _BLOCK[0] = 0
    time.sleep(PACE)
    return out


def simplify(model):
    """Nom commercial probable d'un code usine : GSX-R1000K1 -> GSX-R1000, MT125A -> MT125."""
    m = re.sub(r"(?<=\d)\s?(?:K\d{1,2}|L\d|U[A-Z]{0,2}\d?|[A-Z]{1,2}\d?|Rseu)$", "", model.strip(), flags=re.I).strip()
    return m if m != model and len(compact(m)) >= 4 and re.search(r"[a-z]", m, re.I) else None


def bing_images(brand, model, year, n=15):
    r = _bing_images(brand, model, year, n)
    s2 = simplify(model)
    if len(r) < 5 and s2:
        have = {x["url"] for x in r}
        # nom simplifié : le millésime doit être cité et très proche
        r += [x for x in _bing_images(brand, s2, year, n, strict=True) if x["url"] not in have]
    return r[:n]


def _bing_images(brand, model, year, n, strict=False):
    nm = norm(model)
    want = digits(model)
    words = [t for t in nm.split() if not t.isdigit() and len(t) >= 2]
    qs = [(f"{brand} {model} {year} side view studio", "en-US,en"), (f"{brand} {model} {year} profil droit moto", "fr-FR,fr"),
          (f"{brand} {model} {year} Seitenansicht", "de-DE,de"), (f"{brand} {model} right side", "en-US,en")]
    res = {}
    for k, (q, lang) in enumerate(qs):
        if k >= 2 and len(res) >= 12:
            break
        for rank, (u, pg, t) in enumerate(_bing(q, lang)[:35]):
            txt = f"{t} {requests.utils.unquote(u)} {requests.utils.unquote(pg)}"
            if _BAD.search(txt) or u in res:
                continue
            c = compact(txt)
            if compact(brand)[:5] not in c:
                continue
            # le nom complet doit figurer d'un seul tenant, sinon tous ses mots et nombres
            full = compact(model) in c
            if not full and not (all(d in c for d in want) and all(w in c for w in words)):
                continue
            ys = [int(y) for y in re.findall(r"(?<!\d)(19[5-9]\d|20[0-2]\d)(?!\d)", f"{t} {u}")]
            near = min((abs(y - year) for y in ys), default=None) if year else None
            if near is not None and near > 3:
                continue
            if strict and (near is None or near > 1):
                continue
            res[u] = (2 * full + 2 * bool(_SIDE.search(f"{t} {u}")) + (2 if near == 0 else 1 if near == 1 else 0) - rank / 20, u, pg)
    top = sorted(res.values(), reverse=True)[:n]
    print("bing", brand, model, year, len(res), flush=True)
    return [{"url": u, "page": pg} for _, u, pg in top]


def main(path):
    items = json.load(open(path))
    if not any(it.get("ext") or it.get("commons") or it.get("wiki") or it.get("bikez") or it.get("bing") for it in items):
        return
    kept = []
    for it in items:
        if not (it.get("ext") or it.get("commons") or it.get("wiki") or it.get("bikez") or it.get("bing")):
            kept.append(it); continue
        b, m, y = it["brand"], it.get("search_model", it["model"]), int(it.get("year") or 0)
        ims = bing_images(b, m, y) if it.get("bing") else bikez_images(b, m, y) if it.get("bikez") else wiki_images(b, m, y) if it.get("wiki") else commons_images(b, m, y) if it.get("commons") else mn_images(b, m, y) + ms_images(b, m, y)
        print(it["slug"], len(ims), [i["url"].rsplit("/", 1)[-1] for i in ims], flush=True)
        if ims:
            it["images"] = ims
            it["pages"] = []
            it["no_mp"] = True
            it["spec_sites"] = False
            it.pop("bing", None)
            kept.append(it)
    if _BLOCK[0] >= 6:
        print("RECHERCHE INTERROMPUE : le moteur ne répond plus", flush=True)
    json.dump(kept, open(path, "w"), ensure_ascii=False, indent=1)
    print(len(kept), "modèles avec photo trouvée sur", len(items), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
