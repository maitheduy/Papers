#!/usr/bin/env python3
"""Tạo trang cho mọi bài Zenodo của một ORCID trên trang GitHub Pages này.

    python tools/tao_trang.py --limit 10   # tạo thêm tối đa 10 bài mới
    python tools/tao_trang.py              # tạo tất cả

Chỉ dùng thư viện chuẩn của Python (3.10 trở lên). Chạy lại nhiều lần được:
bài đã có thì chỉ cập nhật khi Zenodo thay đổi, trang viết tay không bị ghi đè,
và không trang nào bị xóa.
"""
import argparse, hashlib, html, json, os, re, sys, time, unicodedata
import urllib.error, urllib.parse, urllib.request
from html.parser import HTMLParser
from pathlib import Path

ORCID = "0009-0009-8735-6264"
SITE = "https://maitheduy.github.io/Papers/"
API = "https://zenodo.org/api/records"
NAME_VI = "Mai Thế Duy"
PEN = "S.S. DUYMT"
TITLE_VI = "Dr.rer.nat Mai Thế Duy"
ALT_NAMES = [NAME_VI, PEN, "S.S DUYMT", "Mai The Duy", TITLE_VI]
MARK = "<!-- tao_trang.py -->"          # trang có dấu này mới được ghi đè
TEMPLATE = 2                             # tăng số này khi đổi mẫu trang
SCHOLAR_MAX = 5 * 1000 * 1000            # Scholar chỉ nhận tệp tới 5 MB
HOST_MAX = 25 * 1000 * 1000              # lớn hơn thì chỉ dẫn về Zenodo
SITE_MAX = 900 * 1000 * 1000             # GitHub Pages giới hạn 1 GB

TYPES = {  # loại Zenodo: (nhãn tiếng Việt, kiểu schema.org)
    "preprint": ("Bản thảo nghiên cứu (Preprint)", "ScholarlyArticle"),
    "article": ("Bài báo", "ScholarlyArticle"),
    "conferencepaper": ("Bài hội nghị", "ScholarlyArticle"),
    "workingpaper": ("Bài nghiên cứu", "ScholarlyArticle"),
    "report": ("Báo cáo", "Report"),
    "section": ("Chương sách", "Chapter"),
    "book": ("Sách", "Book"),
    "thesis": ("Luận văn", "Thesis"),
    "lesson": ("Bài giảng", "LearningResource"),
    "presentation": ("Bài trình bày", "PresentationDigitalDocument"),
    "poster": ("Poster", "CreativeWork"),
    "video": ("Video", "VideoObject"),
    "image": ("Hình ảnh", "ImageObject"),
    "software": ("Phần mềm", "SoftwareSourceCode"),
    "dataset": ("Dữ liệu", "Dataset"),
}
SCHOLARLY = {"preprint", "article", "conferencepaper", "workingpaper", "report", "section", "thesis"}
LANG = {"vie": "vi", "eng": "en", "deu": "de", "ger": "de", "fra": "fr"}
LANG_NAME = {"vi": "Vietnamese", "en": "English", "de": "German", "fr": "French"}

esc = lambda s: html.escape(str(s), quote=True)
nfc = lambda s: unicodedata.normalize("NFC", str(s or ""))
squash = lambda s: re.sub(r"\s+", " ", nfc(s)).strip()


# ---------- Lấy dữ liệu từ Zenodo ----------

_last = {}

def get(url, gap, accept="*/*", limit=None):
    """Tải một địa chỉ, giãn cách các lần gọi và thử lại khi Zenodo báo bận."""
    kind = "api" if accept == "application/json" else "file"
    for attempt in range(6):
        wait = _last.get(kind, 0) + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last[kind] = time.monotonic()
        try:
            req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "papers-site-builder/1"})
            with urllib.request.urlopen(req, timeout=90) as r:
                data = r.read() if limit is None else r.read(limit + 1)
            if limit is not None and len(data) > limit:
                raise ValueError("tệp lớn hơn kích thước đã khai báo")
            return data
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == 5:
                raise
            after = e.headers.get("Retry-After", "")
            print(f"Zenodo trả lời {e.code}, thử lại lần {attempt + 1}")
            time.sleep(min(int(after) if after.isdigit() else gap * 5 * 2 ** attempt, 120))
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == 5:
                raise
            print(f"Mất kết nối tới Zenodo, thử lại lần {attempt + 1}")
            time.sleep(gap * 5 * 2 ** attempt)


def fetch_records(gap):
    records, page, total = {}, 1, None
    while True:
        q = urllib.parse.urlencode({"q": f'creators.orcid:"{ORCID}"', "size": 25, "page": page, "sort": "mostrecent"})
        hits = json.loads(get(f"{API}?{q}", gap, "application/json"))["hits"]
        total = hits["total"] if isinstance(hits["total"], int) else hits["total"]["value"]
        if not hits["hits"]:
            break
        for h in hits["hits"]:
            records[str(h["id"])] = h
        if len(records) >= total:
            break
        page += 1
        print(f"Đã nhận {len(records)}/{total} bài")
    print(f"Zenodo báo có {total} bài, đã nhận {len(records)} bài.")
    if not records:
        sys.exit("Không nhận được bài nào từ Zenodo. Dừng lại, không thay đổi gì.")
    return list(records.values()), total


# ---------- Chuẩn hóa một bản ghi ----------

class Blocks(HTMLParser):
    """Đổi mô tả HTML của Zenodo thành các đoạn chữ thuần, bỏ mọi thẻ và mã."""
    BREAK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "table", "blockquote", "pre", "hr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.cur, self.skip, self.li = [], [], 0, False

    def flush(self):
        t = squash("".join(self.cur))
        if t:
            self.out.append(("li" if self.li else "p", t))
        self.cur = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in self.BREAK:
            self.flush()
            if tag == "li":
                self.li = True
        elif tag in ("td", "th"):
            self.cur.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BREAK:
            self.flush()
            if tag == "li":
                self.li = False

    def handle_data(self, d):
        if not self.skip:
            self.cur.append(d)


def paragraphs(desc):
    p = Blocks()
    p.feed(desc or "")
    p.close()
    p.flush()
    return p.out


def slug(name):
    stem = re.sub(r"\.pdf$", "", nfc(name), flags=re.I).replace("đ", "d").replace("Đ", "D")
    stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode()
    stem = re.sub(r"[^A-Za-z0-9]+", "-", stem).strip("-")[:80].strip("-")
    return (stem or "toan-van") + ".pdf"


def normalise(h):
    m = h["metadata"]
    rt = m.get("resource_type") or {}
    kind = rt.get("subtype") or rt.get("type") or "other"
    if kind not in TYPES:
        kind = rt.get("type") if rt.get("type") in TYPES else kind
    title = squash(m["title"])
    keywords = []
    for k in m.get("keywords") or []:
        for part in re.split(r"[;\n]", k):
            part = squash(part)
            if part and part.lower() not in (x.lower() for x in keywords):
                keywords.append(part)
    lang = LANG.get(m.get("language") or "")
    if not lang:
        lang = "vi" if re.search(r"[ăâđêôơưĂÂĐÊÔƠƯ\u1ea0-\u1ef9]", title) else "en"
    date = str(m.get("publication_date") or h.get("created", ""))[:10]
    if not re.fullmatch(r"\d{4}(-\d\d){0,2}", date):
        date = str(h.get("created", ""))[:10]
    lic = m.get("license")
    lic = (lic.get("id") if isinstance(lic, dict) else lic) or ""
    pdf = None
    if m.get("access_right", "open") == "open":
        for f in h.get("files") or []:
            if str(f.get("key", "")).lower().endswith(".pdf"):
                pdf = {"key": nfc(f["key"]), "size": int(f["size"]), "url": f["links"]["self"],
                       "md5": str(f.get("checksum", "")).removeprefix("md5:")}
                break
    rid = str(h["id"])
    return {
        "id": rid, "concept": str(h.get("conceptrecid") or rid), "title": title, "kind": kind,
        "date": date, "modified": str(h.get("modified") or h.get("updated") or date)[:10],
        "doi": m.get("doi") or h.get("doi") or f"10.5281/zenodo.{rid}", "conceptdoi": h.get("conceptdoi") or "",
        "authors": [{"name": squash(c["name"]), "affiliation": squash(c.get("affiliation")),
                     "me": ORCID in str(c.get("orcid") or "")} for c in m.get("creators") or []],
        "keywords": keywords, "lang": lang, "version": squash(m.get("version")), "license": lic,
        "blocks": paragraphs(m.get("description")), "pdf": pdf,
    }


# ---------- Viết trang ----------

NAV = (f'<a class="skip" href="#main">Đến nội dung chính</a>\n<header class="site-header"><nav class="wrap nav" aria-label="Điều hướng chính">'
       f'<a class="brand" href="{SITE}">DUYMT <span> / </span> Papers</a><div><a href="{SITE}#publications">Công trình</a>'
       f'<a href="https://orcid.org/{ORCID}" rel="me">ORCID</a></div></nav></header>')
FOOT = f'<footer class="site-footer wrap"><a href="{SITE}">DUYMT Papers</a><span>Bản lưu trữ học thuật · GitHub Pages</span></footer>'


def size_vi(n):
    return (f"{n/1e6:.1f} MB" if n >= 1e6 else f"{n/1e3:.1f} kB").replace(".", ",")


def date_vi(d):
    p = d.split("-")
    return {3: "{2} tháng {1} năm {0}", 2: "tháng {1} năm {0}", 1: "năm {0}"}[len(p)].format(*p)


def label(r):
    return TYPES.get(r["kind"], ("Tài liệu", ""))[0]


def shown(a):
    return f"{NAME_VI} ({PEN})" if a["me"] else a["name"]


def clip(text, n):
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0].rstrip(" ,;:.–—-") + "…"


def render(r, pdf_name, folder):
    url = f"{SITE}papers/{folder}/"
    pdf_url = url + urllib.parse.quote(pdf_name) if pdf_name else None
    kind, schema = TYPES.get(r["kind"], ("Tài liệu", "CreativeWork"))
    text = " ".join(t for _, t in r["blocks"]) or r["title"]
    zen = f"https://zenodo.org/records/{r['id']}"
    doi = f"https://doi.org/{r['doi']}"
    lead = next((t for tag, t in r["blocks"] if tag == "p" and len(t) >= 150), text)   # bỏ các dòng nhãn đầu mô tả
    metas = [("description", clip(lead, 300)), ("citation_title", r["title"])]
    for a in r["authors"]:
        metas.append(("citation_author", a["name"]))
        if a["affiliation"]:
            metas.append(("citation_author_institution", a["affiliation"]))
        if a["me"]:
            metas.append(("citation_author_orcid", ORCID))
    metas += [("citation_publication_date", r["date"].replace("-", "/")), ("citation_doi", r["doi"]), ("citation_language", r["lang"])]
    if pdf_url and r["pdf"]["size"] <= SCHOLAR_MAX:
        metas.append(("citation_pdf_url", pdf_url))
    if r["keywords"]:
        metas.append(("citation_keywords", "; ".join(r["keywords"])))
    metas += [("DC.title", r["title"])] + [("DC.creator", a["name"]) for a in r["authors"]]
    metas += [("DC.date.issued", r["date"]), ("DC.identifier", doi), ("DC.language", r["lang"]), ("DC.publisher", "Zenodo")]

    people = []
    for a in r["authors"]:
        p = {"@type": "Person", "name": a["name"]}
        if a["me"]:
            p |= {"@id": f"https://orcid.org/{ORCID}", "alternateName": ALT_NAMES, "sameAs": f"https://orcid.org/{ORCID}"}
        if a["affiliation"]:
            p["affiliation"] = {"@type": "Organization", "name": a["affiliation"]}
        people.append(p)
    ld = {"@context": "https://schema.org", "@type": schema, "@id": url + "#article", "url": url, "mainEntityOfPage": url,
          "name": r["title"], "headline": r["title"], "author": people, "datePublished": r["date"], "dateModified": r["modified"],
          "inLanguage": r["lang"], "abstract": clip(text, 5000), "keywords": r["keywords"],
          "identifier": {"@type": "PropertyValue", "propertyID": "DOI", "value": r["doi"]}, "sameAs": [doi, zen],
          "publisher": {"@type": "Organization", "name": "Zenodo", "url": "https://zenodo.org/"}, "isAccessibleForFree": True}
    if pdf_url:
        ld["encoding"] = {"@type": "MediaObject", "contentUrl": pdf_url, "encodingFormat": "application/pdf"}
    ld_text = json.dumps(ld, ensure_ascii=False, indent=2).replace("<", "\\u003c")

    abstract, in_list = [], False
    for tag, t in r["blocks"] or [("p", r["title"])]:
        if (tag == "li") != in_list:
            abstract.append("<ul>" if tag == "li" else "</ul>")
            in_list = tag == "li"
        abstract.append(f"<li>{esc(t)}</li>" if tag == "li" else f'<p class="abstract">{esc(t)}</p>')
    if in_list:
        abstract.append("</ul>")

    names = ", ".join(shown(a) for a in r["authors"])
    affs = " · ".join(dict.fromkeys(a["affiliation"] for a in r["authors"] if a["affiliation"]))
    read = f'<a class="primary" href="{esc(urllib.parse.quote(pdf_name))}">Đọc toàn văn PDF <span aria-hidden="true">↗</span></a>' if pdf_name else ""
    details = [("Tác giả", esc(", ".join(f"{TITLE_VI}, bút danh {PEN}" if a["me"] else a["name"] for a in r["authors"]))),
               ("DOI phiên bản này", f'<a href="{esc(doi)}">{esc(r["doi"])}</a>')]
    if r["conceptdoi"]:
        details.append(("DOI mọi phiên bản", f'<a href="https://doi.org/{esc(r["conceptdoi"])}">{esc(r["conceptdoi"])}</a>'))
    details += [("Nguồn công bố", f'<a href="{zen}">Zenodo{" · " + esc(r["version"]) if r["version"] else ""}</a>'), ("Loại tài liệu", esc(kind))]
    if pdf_name:
        details.append(("Toàn văn", f'<a href="{esc(urllib.parse.quote(pdf_name))}">{esc(r["pdf"]["key"])}</a><br><span class="note">{size_vi(r["pdf"]["size"])}</span>'))
    if r["license"]:
        details.append(("Giấy phép", esc(r["license"].upper())))
    kw = ""
    if r["keywords"]:
        kw = ('\n        <section aria-labelledby="keywords"><h2 id="keywords">Từ khóa</h2><ul class="keywords">'
              + "".join(f"<li>{esc(k)}</li>" for k in r["keywords"]) + "</ul></section>")
    nl = "\n"
    return f"""<!doctype html>
{MARK}
<html lang="{r['lang']}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{esc(r['title'])} | {esc(names)}</title>
  <link rel="canonical" href="{url}">
  <meta name="robots" content="index, follow">
{nl.join(f'  <meta name="{k}" content="{esc(v)}">' for k, v in metas)}
  <script type="application/ld+json">
{ld_text}
  </script>
  <link rel="stylesheet" href="../../assets/style.css">
</head>
<body>
{NAV}
<main id="main" class="wrap">
  <article>
    <p class="breadcrumb"><a href="{SITE}#publications">Công trình</a> <span aria-hidden="true">/</span> {esc(kind)}</p>
    <header class="article-header">
      <h1 class="citation_title">{esc(r['title'])}</h1>
      <p class="author">{esc(names)}</p>
      <p class="affiliation">{esc(affs)}{' · ' if affs else ''}<a href="https://orcid.org/{ORCID}" rel="me">ORCID {ORCID}</a></p>
      <p class="pub-date"><time datetime="{r['date']}">{date_vi(r['date'])}</time> · {esc(kind)}</p>
      <div class="actions">{read}<a class="secondary" href="{esc(doi)}">DOI / Zenodo <span aria-hidden="true">↗</span></a></div>
    </header>
    <div class="article-grid">
      <div class="content">
        <section aria-labelledby="abstract"><h2 id="abstract">Tóm tắt</h2>
{nl.join(abstract)}
        </section>{kw}
        <section aria-labelledby="cite"><h2 id="cite">Trích dẫn</h2><p class="citation">{esc('; '.join(a['name'] for a in r['authors']))} ({r['date'][:4]}). {esc(r['title'])}. Zenodo. <a href="{esc(doi)}">{esc(doi)}</a></p><div class="textlinks"><a href="citation.bib" download>BibTeX</a><a href="citation.ris" download>RIS</a><a href="{zen}">Bản ghi gốc</a></div></section>
      </div>
      <aside class="details" aria-label="Thông tin công bố">
        <h2>Thông tin công bố</h2>
        <dl>{''.join(f'<dt>{k}</dt><dd>{v}</dd>' for k, v in details)}</dl>
        <p class="note">Nội dung lấy từ bản ghi Zenodo. DOI dẫn đến bản ghi chính thức.</p>
      </aside>
    </div>
  </article>
</main>
{FOOT}
</body>
</html>
"""


def bibtex(r):
    clean = lambda s: re.sub(r"([&%#_$])", r"\\\1", re.sub(r"[{}\\]", "", s))
    return (f"@misc{{maitheduy{r['id']},\n  author = {{{' and '.join(clean(a['name']) for a in r['authors'])}}},\n"
            f"  title = {{{{{clean(r['title'])}}}}},\n  year = {{{r['date'][:4]}}},\n  publisher = {{Zenodo}},\n"
            f"  doi = {{{r['doi']}}},\n  url = {{https://doi.org/{r['doi']}}},\n  language = {{{LANG_NAME.get(r['lang'], r['lang'])}}}\n}}\n")


def ris(r):
    rows = [("TY", "GEN")] + [("AU", a["name"]) for a in r["authors"]]
    rows += [("TI", r["title"]), ("PY", r["date"][:4]), ("DA", r["date"].replace("-", "/")), ("PB", "Zenodo"), ("DO", r["doi"]),
             ("UR", f"https://doi.org/{r['doi']}"), ("LA", LANG_NAME.get(r["lang"], r["lang"])), ("ER", "")]
    return "".join(f"{k}  - {v}\n" for k, v in rows)


# ---------- Trang chủ và sitemap ----------

def homepage(root, entries):
    path = root / "index.html"
    src = path.read_text(encoding="utf-8")
    out, month = ['<section id="publications" aria-label="Danh sách công trình">'], None
    for e in entries:
        ym = e["date"][:7]
        if ym != month:
            month = ym
            out.append(f'    <h2 class="year">{"Tháng " + ym[5:] + " năm " + ym[:4] if len(ym) == 7 else "Năm " + ym}</h2>')
        base = f"papers/{e['dir']}/"
        pdf = f'<a href="{esc(base + urllib.parse.quote(e["pdf"]))}">Toàn văn PDF ↗</a>' if e["pdf"] else ""
        out.append(
            f'    <div class="publication"><p class="eyebrow">{".".join(reversed(e["date"].split("-")))} · {esc(e["label"])}</p>'
            f'<h3><a href="{base}">{esc(e["title"])}</a></h3>\n      <p class="pub-author">{esc(e["authors"])}</p>'
            f'<p class="note">DOI: <a href="https://doi.org/{esc(e["doi"])}">{esc(e["doi"])}</a></p>'
            f'<div class="textlinks"><a href="{base}">Tóm tắt &amp; trích dẫn</a>{pdf}<a href="https://zenodo.org/records/{e["id"]}">Zenodo ↗</a></div>\n    </div>')
    block = "\n".join(out) + "\n  </section>"
    new, n = re.subn(r'<section id="publications".*?</section>', lambda _: block, src, count=1, flags=re.S)
    if n != 1:
        sys.exit('index.html không còn khối <section id="publications">. Dừng lại, chưa ghi trang chủ.')
    path.write_text(new, encoding="utf-8")


def sitemap(root, entries):
    rows = [f"  <url><loc>{SITE}</loc></url>"]
    for e in entries:
        base, mod = f"{SITE}papers/{e['dir']}/", f"<lastmod>{e['modified']}</lastmod>"
        rows.append(f"  <url><loc>{base}</loc>{mod}</url>")
        if e["pdf"]:
            rows.append(f"  <url><loc>{esc(base + urllib.parse.quote(e['pdf']))}</loc>{mod}</url>")
    (root / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                                      + "\n".join(rows) + "\n</urlset>\n", encoding="utf-8")


# ---------- Chạy ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=Path(__file__).resolve().parent.parent, type=Path)
    ap.add_argument("--limit", type=int, default=0, help="số bài mới tối đa trong lần chạy này, 0 là tất cả")
    ap.add_argument("--api-gap", type=float, default=2.2)
    ap.add_argument("--file-gap", type=float, default=2.0)
    ap.add_argument("--minutes", type=float, default=60, help="sau ngần này phút thì dừng và lưu, phần còn lại để lần sau")
    a = ap.parse_args()
    stop = time.monotonic() + a.minutes * 60
    sys.stdout.reconfigure(line_buffering=True)
    root, db_path = a.root, a.root / "papers" / "danh-sach.json"
    db = json.loads(db_path.read_text(encoding="utf-8")) if db_path.exists() else {}

    raw, total = fetch_records(a.api_gap)
    records = [normalise(h) for h in raw]
    records = [r for r in records if any(x["me"] for x in r["authors"])]
    # Bài học thuật trước, mới nhất trước
    records.sort(key=lambda r: r["date"], reverse=True)
    records.sort(key=lambda r: r["kind"] not in SCHOLARLY)

    used = sum(f.stat().st_size for f in root.rglob("*") if f.is_file() and ".git" not in f.relative_to(root).parts)
    new = updated = kept = waiting = 0
    warn, failed = [], []
    for r in records:
        old = db.get(r["concept"])
        folder = old["dir"] if old else r["id"]       # phiên bản mới giữ nguyên địa chỉ cũ
        d = root / "papers" / folder
        page = d / "index.html"
        entry = {"id": r["id"], "dir": folder, "title": r["title"], "date": r["date"], "modified": r["modified"], "doi": r["doi"],
                 "label": label(r), "authors": ", ".join(shown(x) for x in r["authors"]), "pdf": None, "md5": "", "template": TEMPLATE}
        if page.exists() and MARK not in page.read_text(encoding="utf-8"):
            pdfs = sorted(p.name for p in d.glob("*.pdf"))
            entry["pdf"] = pdfs[0] if pdfs else None
            hand = page.read_text(encoding="utf-8")
            crumb = re.search(r'class="breadcrumb">.*?</span>\s*([^<]+)</p>', hand, re.S)
            if crumb:
                entry["label"] = html.unescape(crumb[1]).strip()   # giữ cách gọi của trang viết tay
            if r["doi"] not in hand:
                warn.append(f"{folder}: trang viết tay chưa có DOI mới {r['doi']}, cần sửa tay.")
            db[r["concept"]] = entry
            kept += 1
            continue
        if not page.exists() and a.limit and new >= a.limit:
            waiting += 1
            continue
        same = old and page.exists() and all(old.get(k) == entry[k] for k in ("id", "modified", "template"))
        if same and (not r["pdf"] or old["md5"] == r["pdf"]["md5"] or not old["pdf"]):
            kept += 1
            continue
        if time.monotonic() > stop:
            waiting += 1
            continue
        try:
            pdf_name = None
            if r["pdf"]:
                p = r["pdf"]
                name = old["pdf"] if old and old["pdf"] else slug(p["key"])
                have = d / name
                if have.exists() and p["md5"] and hashlib.md5(have.read_bytes()).hexdigest() == p["md5"]:
                    pdf_name = name
                elif p["size"] > HOST_MAX:
                    warn.append(f"{r['id']}: PDF {size_vi(p['size'])} quá lớn, trang chỉ dẫn về Zenodo.")
                elif used + p["size"] > SITE_MAX:
                    warn.append(f"{r['id']}: trang sắp chạm 1 GB, PDF chỉ dẫn về Zenodo.")
                else:
                    data = get(p["url"], a.file_gap, limit=p["size"])
                    if p["md5"] and hashlib.md5(data).hexdigest() != p["md5"]:
                        raise ValueError("PDF tải về không khớp mã kiểm tra của Zenodo")
                    if b"%PDF-" not in data[:1024]:
                        raise ValueError("tệp tải về không phải PDF")
                    d.mkdir(parents=True, exist_ok=True)
                    have.write_bytes(data)
                    used += len(data)
                    pdf_name = name
                if pdf_name and p["size"] > SCHOLAR_MAX:
                    warn.append(f"{r['id']}: PDF {size_vi(p['size'])} vượt 5 MB, Scholar sẽ không đọc toàn văn.")
                entry["md5"] = p["md5"]
            entry["pdf"] = pdf_name
            existed = page.exists()
            d.mkdir(parents=True, exist_ok=True)
            (d / "citation.bib").write_text(bibtex(r), encoding="utf-8")
            (d / "citation.ris").write_text(ris(r), encoding="utf-8")
            page.write_text(render(r, pdf_name, folder), encoding="utf-8")
            db[r["concept"]] = entry
            updated, new = updated + existed, new + (not existed)
            print(f"{'cập nhật' if existed else 'mới'}  {folder}  {r['title'][:80]}")
        except Exception as e:                        # một bài lỗi không làm hỏng các bài khác
            failed.append(f"{r['id']}: {type(e).__name__}: {e}")

    entries = sorted(db.values(), key=lambda e: (e["date"], int(e["id"])), reverse=True)
    homepage(root, entries)
    sitemap(root, entries)
    db_path.write_text(json.dumps(db, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    report = [f"Zenodo có {total} bài. Trang Papers hiện có {len(entries)} bài.",
              f"Lần này: {new} bài mới, {updated} bài cập nhật, {kept} bài giữ nguyên, {waiting} bài chờ lần sau, {len(failed)} bài lỗi."]
    if len(raw) < total:
        report.append(f"Zenodo chỉ trả về {len(raw)}/{total} bài. Hãy chạy lại sau.")
    report += ["", "Lỗi (chạy lại để thử tiếp):", *("- " + x for x in failed)] if failed else []
    report += ["", "Lưu ý:", *("- " + x for x in warn)] if warn else []
    print("\n" + "\n".join(report))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("## Kết quả\n\n" + "\n".join(report) + "\n")


if __name__ == "__main__":
    main()
