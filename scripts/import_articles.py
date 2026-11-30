#!/usr/bin/env python3
"""Import the original papers into the static site (no network access).

Requires: PyMuPDF and beautifulsoup4. Usage:
  python3 scripts/import_articles.py /path/to/downloads
The directory must contain seics2024.pdf, stud2022.pdf and the eLIBRARY
files named in SOURCES. Published HTML has no Python or JavaScript dependency.
PDF illustrations, tables and displayed equations are retained as image crops;
their available text is also included in an expandable transcription.
"""

from __future__ import annotations

import argparse
from collections import Counter
from html import escape
import json
from pathlib import Path
import re

from bs4 import BeautifulSoup
import pymupdf as fitz

# Some embedded math fonts advertise a bounding box several lines tall. Use
# glyph heights so that equations cannot reorder or swallow adjacent prose.
fitz.TOOLS.set_small_glyph_heights(True)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "scientific_works/articles"
SOURCES = {
    "rudnev-reference-code": ("seics2024.pdf", 62, 69),
    "rudnev-multiculturalism": ("67345850_44981515.pdf", 85, 88),
    "rudnev-terrorism": ("53810766_86787240.pdf", 74, 79),
    "rudnev-smart-home": ("stud2022.pdf", 16, 20),
    "grigoriev-grammar-disciplines": ("89104237_78044869.pdf", 45, 50),
    "grigoriev-physics-engines": ("seics2024.pdf", 272, 279),
    "grigoriev-cad-knowledge-integration": ("seics2024.pdf", 287, 293),
    "grigoriev-visio-design-language": ("seics2024.pdf", 294, 304),
    "grigoriev-intelligent-telegram-bots": ("seics2024.pdf", 305, 310),
    "grigoriev-idef-metaheuristic-shell": ("67350332_58125283.pdf", 46, 51),
    "grigoriev-finite-element-products": ("79563126_15214059.pdf", 63, 69),
    "grigoriev-nonfactor-structures": ("82392130_84482858.pdf", 32, 38),
    "grigoriev-algorithm-transformations": ("61331791_26718118.pdf", 137, 137),
    "grigoriev-uml-idef0-ontologies": ("61331822_86195351.pdf", 156, 161),
    "grigoriev-physical-semantics-ontologies": ("61331773_59745767.pdf", 87, 92),
    "grigoriev-tree-adjoining-grammar": ("54646442_59505441.pdf", 17, 22),
    "grigoriev-ontology-editors-education": ("54476698_41833932.pdf", 47, 52),
}


def norm(text):
    return re.sub(r"[^\w]", "", text.casefold())


def plain(line):
    return "".join(s["text"] for s in line["spans"]).strip()


def running(text, rect, height, page_number=None):
    t = " ".join(text.split())
    if not t or re.fullmatch(r"[_\s]+", t):
        return True
    if page_number is not None and t == str(page_number) and (rect.y0 < 100 or rect.y0 > height - 120):
        return True
    return (rect.y0 < 100 and (
        t.startswith(("ИНФОРМАТИКА И КИБЕРНЕТИКА", "№ ", "Материалы VIII Всероссийской",
                      "СОВРЕМЕННЫЕ ИНФОРМАЦИОННЫЕ ТЕХНОЛОГИИ В ОБРАЗОВАНИИ",
                      "Политическая стратегия мультикультурализма:",
                      "Международный терроризм как инструмент внешней политики",
                      "СЕКЦИЯ 1.", "ПРОГРАММИРОВАНИЯ»"))))


def join_text(parts):
    # Keep lexical hyphens; remove only explicit soft hyphens from PDF text.
    text = " ".join(parts).replace("\u00ad ", "").replace("\u00ad", "")
    return re.sub(r"\s+", " ", text).strip()


def styled(line):
    result = []
    spans = line["spans"]
    base = max((s["size"] for s in spans), default=12)
    baseline = Counter(round(s["origin"][1], 1) for s in spans if s["size"] >= base * .9).most_common(1)
    baseline = baseline[0][0] if baseline else 0
    for s in spans:
        text = escape(s["text"])
        font = s["font"].lower()
        if "italic" in font or "ital" in font:
            text = f"<em>{text}</em>"
        if "bold" in font:
            text = f"<strong>{text}</strong>"
        delta = s["origin"][1] - baseline
        if s["size"] < base * .9 and delta < -1:
            text = f"<sup>{text}</sup>"
        elif s["size"] < base * .9 and delta > 1:
            text = f"<sub>{text}</sub>"
        result.append(text)
    return "".join(result).strip()


def merge_regions(regions):
    regions = [fitz.Rect(r) for r in regions]
    changed = True
    while changed:
        changed = False
        for i, a in enumerate(regions):
            for j in range(i + 1, len(regions)):
                b = regions[j]
                if (a + (-3, -3, 3, 3)).intersects(b):
                    regions[i] |= b
                    regions.pop(j)
                    changed = True
                    break
            if changed:
                break
    return regions


def extract_page(page, slug, page_number, first, title, two_columns, heading_counter):
    lines = []
    for bi, block in enumerate(page.get_text("dict")["blocks"]):
        if block["type"] != 0:
            continue
        for li, line in enumerate(block["lines"]):
            line = dict(line, block=bi, key=(bi, li))
            line["rect"] = fitz.Rect(line["bbox"])
            t = plain(line)
            if running(t, line["rect"], page.rect.height, page_number):
                continue
            # The page title already appears in the site's h1.
            if first and line["rect"].y0 < 230 and len(norm(t)) > 8 and norm(t) in norm(title):
                continue
            lines.append(line)

    # Raster artwork, vector diagrams and ruled tables are kept faithfully.
    regions = [fitz.Rect(i["bbox"]) for i in page.get_image_info()
               if fitz.Rect(i["bbox"]).width > 12 and fitz.Rect(i["bbox"]).height > 12]
    drawings = [d for d in page.get_drawings()
                if not (d['type'] == 'f' and d.get('fill') and min(d['fill']) > .98)]
    for rect in page.cluster_drawings(drawings=drawings, x_tolerance=8, y_tolerance=8):
        rect = fitz.Rect(rect)
        if rect.width > 35 and rect.height > 22 and rect.y0 > 65 and rect.y1 < page.rect.height - 65:
            regions.append(rect)
    artwork_regions = [fitz.Rect(r) for r in regions]

    # Displayed formulae can contain fraction bars and positioned glyphs that
    # cannot be flattened into prose without changing mathematical notation.
    math_regions = []
    for line in lines:
        t = plain(line)
        math_font = any("math" in s["font"].lower() or "symbol" in s["font"].lower() for s in line["spans"])
        math_chars = bool(re.search(r"[=∑∫∏∈∉⊂⊆∪∩∀∃→⇒≤≥≠𝑎-𝑧]", t))
        cyrillic = len(re.findall(r"[а-яёА-ЯЁ]", t))
        if cyrillic < 8 and ((math_font and math_chars) or
                            (math_chars and re.search(r"[=∑∫∏]", t))):
            r = line["rect"]
            mid = page.rect.width / 2
            if two_columns and r.width < page.rect.width * .55:
                x0, x1 = ((54, mid - 7) if r.x0 < mid else (mid + 7, page.rect.width - 54))
            else:
                x0, x1 = (50, page.rect.width - 50)
            math_rect = fitz.Rect(x0, r.y0 - 2, x1, r.y1 + 2)
            regions.append(math_rect)
            math_regions.append(math_rect)
    regions = merge_regions(regions)

    # Include text labels intersecting an illustration/formula, rather than
    # leaving detached axis labels or diagram nodes in the prose.
    for _ in range(3):
        for ri, r in enumerate(regions):
            for line in lines:
                lr = line["rect"]
                if r.contains((lr.x0 + lr.width / 2, lr.y0 + lr.height / 2)):
                    r |= lr
            regions[ri] = r
        regions = merge_regions(regions)

    items = []
    assigned = set()
    image_count = 0
    for ni, r in enumerate(sorted(regions, key=lambda r: (r.y0, r.x0)), 1):
        r = (r + (-.3, -.3, .3, .3)) & page.rect
        captured = [l for l in lines if r.contains((l["rect"].x0 + l["rect"].width / 2,
                                                   l["rect"].y0 + l["rect"].height / 2))]
        is_formula = any(r.intersects(mr) for mr in math_regions)
        if is_formula and captured and not any(r.intersects(ar) for ar in artwork_regions):
            # Remove the page's centering whitespace, not formula content.
            r.x0 = min(l['rect'].x0 for l in captured) - 4
            r.x1 = max(l['rect'].x1 for l in captured) + 4
        assigned.update(l["key"] for l in captured)
        # A crop must not show clipped pieces of the preceding/following prose.
        captured_keys = {l['key'] for l in captured}
        for line in lines:
            lr = line['rect']
            if line['key'] in captured_keys or lr.x1 <= r.x0 or lr.x0 >= r.x1:
                continue
            if lr.y0 < r.y0 < lr.y1:
                r.y0 = lr.y1 + .6
            if lr.y0 < r.y1 < lr.y1:
                r.y1 = lr.y0 - .6
        rel = f"assets/{slug}/page-{page_number}-{ni}.png"
        dest = OUT / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        page.get_pixmap(clip=r, dpi=170, alpha=False).save(dest)
        transcript = join_text(plain(l) for l in sorted(captured, key=lambda l: (round(l["rect"].y0 / 4), l["rect"].x0)))
        transcription = (f'<details class="figure-text"><summary>Текст иллюстрации или формулы</summary><p>{escape(transcript)}</p></details>' if transcript else "")
        # Equations and table lettering must stay legible on a phone. Scroll
        # these crops horizontally instead of shrinking mathematical notation.
        is_table = len(captured) > 12 and sum(r.intersects(d['rect']) for d in drawings) > 10
        kind = " notation-figure" if is_formula or is_table else ""
        min_width = f' style="min-width: {round(r.width * 1.65)}px"' if kind else ""
        html = (f'<figure class="article-figure{kind}"><div class="figure-viewport" tabindex="0" role="region" aria-label="Иллюстрация к статье">'
                f'<a href="{rel}" target="_blank" rel="noopener" aria-label="Открыть иллюстрацию крупнее">'
                f'<img src="{rel}" alt="Иллюстрация, таблица или формула к статье" loading="lazy" width="{round(r.width * 170 / 72)}" height="{round(r.height * 170 / 72)}"{min_width}></a></div>{transcription}</figure>')
        items.append({"rect": r, "html": html})
        image_count += 1
    remaining = [l for l in lines if l["key"] not in assigned]

    # Read each column from top to bottom. Full-width matter (abstracts, artwork,
    # tables) separates the page into horizontal reading bands.
    for line in remaining:
        items.append({"rect": line["rect"], "line": line})
    mid = page.rect.width / 2
    def wide(it):
        r = it["rect"]
        return r.x0 < mid - 35 and r.x1 > mid + 35
    if two_columns:
        wide_items = sorted([it for it in items if wide(it)], key=lambda it: it["rect"].y0)
        bands = []
        for it in wide_items:
            r = it["rect"]
            if bands and r.y0 < bands[-1][1] + 3:
                bands[-1][1] = max(bands[-1][1], r.y1)
            else:
                bands.append([r.y0, r.y1])
        def order(it):
            r = it["rect"]
            y = (r.y0 + r.y1) / 2
            for n, (a, b) in enumerate(bands):
                if y < a:
                    return (2*n, 0 if r.x0 < mid else 1, r.y0, r.x0)
                if y <= b:
                    return (2*n+1, 0, r.y0, r.x0)
            return (2*len(bands), 0 if r.x0 < mid else 1, r.y0, r.x0)
        items.sort(key=order)
    else:
        items.sort(key=lambda it: (it["rect"].y0, it["rect"].x0))

    chunks = []
    buffer = []
    headings = []

    def flush():
        if not buffer:
            return
        text = join_text(plain(l) for l in buffer)
        rendered = ""
        for n, line in enumerate(buffer):
            separator = " " if rendered else ""
            if n and re.search(r"[а-яёa-z]-$", plain(buffer[n-1]), re.I) and re.match(r"^[а-яёa-z]", plain(line)):
                separator = ""
            rendered += separator + styled(line)
        rendered = re.sub(r"\s+", " ", rendered).replace("\u00ad ", "").replace("\u00ad", "").strip()
        # A hard line break after a hyphen is not an inter-word space.
        spans = [s for l in buffer for s in l["spans"] if s["text"].strip()]
        weighted = sum(len(s["text"]) for s in spans) or 1
        bold_italic = sum(len(s["text"]) for s in spans if "bold" in s["font"].lower()
                          and ("italic" in s["font"].lower() or "ital" in s["font"].lower())) / weighted
        heading = (len(text) < 220 and bold_italic > .8) or text.casefold() in {
            "литература", "список литературы", "библиографический список", "references",
            "введение", "заключение", "выводы", "аннотация"}
        if heading:
            heading_counter[0] += 1
            hid = f"section-{heading_counter[0]}"
            chunks.append(f'<h2 id="{hid}">{rendered}</h2>')
            headings.append((hid, text))
        elif re.match(r"^Рис(?:унок|\.)\s*\d", text):
            chunks.append(f'<p class="figure-caption">{rendered}</p>')
        else:
            chunks.append(f"<p>{rendered}</p>")
        buffer.clear()

    for item in items:
        if "html" in item:
            flush()
            chunks.append(item["html"])
            continue
        line = item["line"]
        if buffer:
            prev = buffer[-1]
            # Preserve PDF paragraph boundaries; separate changes of column,
            # and separate paragraphs indented within a single PDF text block.
            column_change = two_columns and (prev["rect"].x0 < mid) != (line["rect"].x0 < mid)
            indent = line["rect"].x0 - min(l["rect"].x0 for l in buffer) > 13
            gap = line["rect"].y0 - prev["rect"].y1
            caption_to_body = re.match(r"^Рис(?:унок|\.)\s*\d", plain(buffer[0])) and line["rect"].x0 < min(l["rect"].x0 for l in buffer) - 15
            if line["block"] != prev["block"] or column_change or gap > 8 or caption_to_body or (indent and gap >= -2):
                flush()
        buffer.append(line)
        assigned.add(line["key"])
    flush()
    assert len(assigned) == len(lines), (slug, page_number, len(assigned), len(lines))
    return "\n".join(chunks), headings, image_count, len(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source_dir", type=Path)
    args = ap.parse_args()
    index_path = ROOT / "scientific_works/index.htm"
    original = index_path.read_text()
    soup = BeautifulSoup(original, "html.parser")
    template = (ROOT / "scientific_works/translations/ll3m.htm").read_text()
    prefix = template.split('        <main id="maintext"')[0]
    prefix = prefix.replace('../css/translations.css', '../css/articles.css')
    # Relative resource paths already match articles/ and translations/.
    suffix = '''        </main>
    </div>
    <nav id="menub" aria-label="Навигация внизу страницы">
        <a class="mitemb" href="../../index.htm">О себе</a>
        <a class="mitemb" href="../../diss/index.htm">Реферат</a>
        <a class="mitemb" href="../index.htm">Научные труды</a>
        <a class="mitemb" href="../../ind/index.htm">Индивидуальный раздел</a>
    </nav>
</body>
</html>
'''
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = []
    slugs = list(SOURCES)
    for i, (slug, (file, first, last)) in enumerate(SOURCES.items()):
        li = soup.find("li", id=slug)
        link = li.h3.a
        title = link.get_text()
        meta = {p.strong.get_text().rstrip(":"): p.get_text().split(":", 1)[1].strip()
                for p in li.find_all("p", recursive=False) if p.strong}
        source = args.source_dir / file
        doc = fitz.open(source)
        is_collection = file in {"seics2024.pdf", "stud2022.pdf"}
        if is_collection:
            paper = fitz.open()
            paper.insert_pdf(doc, from_page=first-1, to_page=last-1)
        else:
            paper = doc
        assert len(paper) == last-first+1, (slug, len(paper), first, last)
        full_text = "".join(p.get_text() for p in paper)
        two_columns = "ИНФОРМАТИКА И КИБЕРНЕТИКА" in full_text[:200]
        headings, contents, figures, line_count = [], [], 0, 0
        count = [0]
        for n, p in enumerate(paper):
            page_number = first + n
            text, hs, imgs, lines = extract_page(p, slug, page_number, n == 0, title, two_columns, count)
            contents.append(f'<section class="article-part" id="page-{page_number}">\n{text}\n</section>')
            headings.extend(hs)
            figures += imgs
            line_count += lines
        category_id = "own-publications" if slug.startswith("rudnev-") else "supervisor-publications"
        category = "Собственные публикации" if slug.startswith("rudnev-") else "Публикации научного руководителя"
        toc = ("<ol>" + "".join(f'<li><a href="#{hid}">{escape(label)}</a></li>' for hid, label in headings) + "</ol>") if headings else ""
        contents_nav = f'<nav class="article-contents" aria-label="Содержание статьи"><strong>Навигация по статье</strong>{toc}</nav>' if toc else ""
        nav = '<a href="../index.htm#'+slug+'">К списку научных трудов</a>'
        if i:
            nav += f'<a href="{slugs[i-1]}.html" rel="prev">Предыдущая статья</a>'
        if i + 1 < len(slugs):
            nav += f'<a href="{slugs[i+1]}.html" rel="next">Следующая статья</a>'
        head = re.sub(r"<title>.*?</title>", f"<title>{escape(title)} — Научные труды</title>", prefix, flags=re.S)
        head = re.sub(r'<meta name="description" content="[^"]*">',
                      f'<meta name="description" content="{escape(title, quote=True)}. Полный текст научной публикации. {escape(meta["Авторы"], quote=True)}">', head)
        head = re.sub(r'<meta name="author" content="[^"]*">',
                      f'<meta name="author" content="{escape(meta["Авторы"], quote=True)}">', head)
        body = f'''        <main id="maintext" class="article-page">
            <nav class="breadcrumbs" aria-label="Хлебные крошки"><a href="../index.htm">Научные труды</a> / <a href="../index.htm#{category_id}">{category}</a></nav>
            <h1>{escape(title)}</h1>
            <div class="article-meta">
                <p><strong>Авторы:</strong> {escape(meta['Авторы'])}</p>
                <p><strong>Источник:</strong> {escape(meta['Источник'])}</p>
            </div>
            {contents_nav}
            <article aria-label="Полный текст публикации">
{chr(10).join(contents)}
            </article>
            <nav class="article-pager" aria-label="Навигация между статьями">{nav}<a href="#top">Наверх</a></nav>
'''
        (OUT / f"{slug}.html").write_text(head + body + suffix)
        # Change only this publication's entry, preserving unrelated source HTML.
        old_li = re.search(r'<li id="'+re.escape(slug)+r'">.*?</li>', original, re.S).group(0)
        new_li = re.sub(r'<h3><a [^>]+>', f'<h3><a href="articles/{slug}.html">', old_li)
        links = (f'                    <p class="publication-links"><a href="articles/{slug}.html">Читать статью (HTML)</a></p>\n                ')
        if 'class="publication-links"' in new_li:
            new_li = re.sub(r'\s*<p class="publication-links">.*?</p>\s*', "\n" + links, new_li, flags=re.S)
        else:
            new_li = new_li.replace("</li>", links + "</li>")
        original = original.replace(old_li, new_li)
        manifest.append({"slug": slug, "title": title, "authors": meta["Авторы"],
                         "citation": meta["Источник"],
                         "html": f"{slug}.html", "pages": list(range(first, last+1)),
                         "figures": figures, "text_lines": line_count})
        print(slug, "pages", len(paper), "figures", figures, "lines", line_count, flush=True)
    index_path.write_text(original)
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
