#!/usr/bin/env python3
"""Import translation originals as static HTML pages in the site's article layout.

Requires beautifulsoup4. Download and import:
  python3 scripts/import_translation_originals.py /path/to/cache --download
Rebuild offline from the same cache:
  python3 scripts/import_translation_originals.py /path/to/cache
The cache holds source HTML and illustration files. No runtime JS is required.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from html import escape
import json
import re
from pathlib import Path
import shutil
import subprocess
from urllib.parse import urldefrag, urljoin, urlsplit

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'scientific_works/originals'
SOURCES = {
    'text2cad': ['https://arxiv.org/html/2409.17106v1'],
    'll3m': ['https://arxiv.org/html/2508.08228v1'],
    'brepnet': ['https://arxiv.org/html/2104.00706v2'],
    'pycatia': ['https://pycatia.readthedocs.io/en/latest/installation.html',
                'https://pycatia.readthedocs.io/en/latest/introduction.html'],
    'brepcheck': ['https://occt3d.com/dev/doc/refman/html/class_b_rep_check___analyzer.html'],
}
LICENSE = 'https://raw.githubusercontent.com/evereux/pycatia/master/LICENSE.txt'


def fetch(url, dest, download):
    if download:
        dest.parent.mkdir(parents=True, exist_ok=True)
        # curl also works with Read the Docs' browser User-Agent requirement.
        subprocess.run(['curl', '--fail', '--location', '--silent', '--show-error',
                        '--retry', '2', '--max-time', '60', '--user-agent',
                        'Mozilla/5.0', url, '--output', str(dest)], check=True)
    if not dest.is_file():
        raise FileNotFoundError(f'{dest}: run with --download to populate the cache')
    return dest.read_bytes()


def source_name(slug, url):
    return ('pycatia-' + Path(urlsplit(url).path).stem if slug == 'pycatia' else slug) + '.html'


def asset_name(url):
    return sha256(url.encode()).hexdigest()[:12] + '-' + Path(urlsplit(url).path).name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_dir', type=Path)
    parser.add_argument('--download', action='store_true')
    args = parser.parse_args()
    cache = args.source_dir
    documents = {}
    assets = {}
    # Fetch everything before changing published pages.
    for slug, urls in SOURCES.items():
        documents[slug] = []
        for url in urls:
            raw = fetch(url, cache / source_name(slug, url), args.download)
            soup = BeautifulSoup(raw, 'html.parser')
            content = soup.select_one('article.ltx_document, div[role=main], div.contents')
            if content is None or len(content.get_text(strip=True)) < 500:
                raise ValueError(f'No article content at {url}')
            documents[slug].append((url, content, sha256(raw).hexdigest()))
            for img in content.select('img[src]'):
                remote = urljoin(url, img['src'])
                assets[remote] = cache / 'assets' / asset_name(remote)
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda item: fetch(item[0], item[1], args.download), assets.items()))
    license_text = fetch(LICENSE, cache / 'pycatia-license.html', args.download).decode()
    template = (ROOT / 'scientific_works/translations/ll3m.htm').read_text()
    prefix, rest = template.split('        <main id="maintext"', 1)
    prefix = prefix.replace('../../css/translations.css', '../../css/articles.css')
    prefix = prefix.replace('</head>', '    <link rel="stylesheet" href="../../css/originals.css">\n</head>')
    suffix = '        </main>' + rest.split('        </main>', 1)[1]
    local_urls = {url: slug + '.html' for slug, urls in SOURCES.items() for url in urls}
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = []
    for i, (slug, docs) in enumerate(documents.items()):
        translated = BeautifulSoup((ROOT / f'scientific_works/translations/{slug}.htm').read_text(), 'html.parser')
        title = translated.select_one('.translation-original').get_text(strip=True)
        metadata = translated.select_one('.translation-meta')
        kept_meta = [str(p) for p in metadata.select('p')
                     if p.strong and p.strong.get_text().startswith(('Автор', 'Источник:', 'Лицензия'))]
        # Keep original attribution and license, with an accurate local-copy notice.
        # Work with DOM rather than truncating an open paragraph.
        meta_soup = BeautifulSoup(''.join(kept_meta), 'html.parser')
        for p in meta_soup.select('p'):
            if 'Изменения:' in p.get_text():
                for node in list(p.contents):
                    if isinstance(node, str) and 'Изменения:' in node:
                        node.replace_with(node.split('Изменения:')[0])
        body, toc = [], []
        for doc_index, (url, content, digest) in enumerate(docs):
            for element in content.select('script, style, iframe, form, object, embed, .headerlink, .dynheader, .dyncontent'):
                element.decompose()
            for element in content.find_all(True):
                for attr in list(element.attrs):
                    if attr.startswith('on') or attr in {'srcset', 'data-src', 'data-srcset'}:
                        del element[attr]
                # Source layout uses fixed widths and fractional column heights.
                # MathML retains its own semantic attributes for native rendering.
                if element.name not in {'math', 'mspace', 'mpadded'}:
                    element.attrs.pop('style', None)
            h1 = content.find('h1')
            if h1 and slug != 'pycatia':
                h1.decompose()  # h1 is supplied by our page template.
            if slug == 'pycatia':
                for h in content.select('h1,h2,h3,h4,h5'):
                    h.name = 'h' + str(min(6, int(h.name[1]) + 1))
                # Both source pages have footnote IDs; namespace their anchors.
                for el in content.select('[id]'):
                    el['id'] = f'part-{doc_index}-' + el['id']
            for a in content.select('a[href]'):
                href = a['href']
                if href.startswith('#'):
                    if slug == 'pycatia':
                        a['href'] = f'#part-{doc_index}-' + href[1:]
                    continue
                remote, fragment = urldefrag(urljoin(url, href))
                if remote in local_urls:
                    dest = local_urls[remote]
                    if slug == 'pycatia' and fragment:
                        dest += f'#part-{SOURCES[slug].index(remote)}-{fragment}'
                    elif fragment:
                        dest += '#' + fragment
                    a['href'] = dest
                else:
                    a['href'] = remote + ('#' + fragment if fragment else '')
                    a['rel'] = ['noopener', 'noreferrer']
            for img in content.select('img[src]'):
                remote = urljoin(url, img['src'])
                relative = Path('assets') / slug / asset_name(remote)
                dest = OUT / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(assets[remote], dest)
                img['src'] = relative.as_posix()
                img['loading'] = 'lazy'
                img['alt'] = img.get('alt') or 'Illustration from ' + title
                img.attrs.pop('width', None)
                img.attrs.pop('height', None)
            for n, h in enumerate(content.select('h2,h3'), 1):
                hid = h.get('id', f'original-{doc_index}-{n}')
                h['id'] = hid
                toc.append(f'<li><a href="#{escape(hid)}">{escape(h.get_text(" ", strip=True))}</a></li>')
            for table in list(content.select('table')):
                if table.find_parent('table') is None:
                    wrapper = BeautifulSoup('<div class="original-table" tabindex="0" role="region" aria-label="Table or equation"></div>', 'html.parser').div
                    table.wrap(wrapper)
            body.append(''.join(str(c) for c in content.contents))
        if slug == 'pycatia':
            body.append('<details><summary>MIT License</summary><pre class="license-text">' + escape(license_text) + '</pre></details>')
        head = BeautifulSoup(prefix, 'html.parser')
        head.title.string = title + ' — Оригинал'
        head.select_one('meta[name=description]')['content'] = title + '. Полный текст оригинала на английском языке.'
        head.select_one('meta[name=author]')['content'] = metadata.p.get_text().split(':', 1)[1].strip()
        # Replace head metadata without reparsing the site shell.
        page_prefix = re.sub(r'<title>.*?</title>', '<title>' + escape(head.title.string) + '</title>', prefix)
        for name in ('description', 'author'):
            value = head.select_one(f'meta[name={name}]')['content']
            page_prefix = re.sub(r'<meta name="' + name + r'" content="[^"]*">',
                                 f'<meta name="{name}" content="{escape(value, quote=True)}">', page_prefix)
        source_links = ''.join(f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">Первоисточник' + (f' ({n+1})' if len(docs) > 1 else '') + '</a>' for n, (url, _, _) in enumerate(docs))
        nav = f'<a href="../translations/{slug}.htm">Читать перевод</a><a href="../index.htm#translation-{slug}">К списку научных трудов</a>'
        slugs = list(SOURCES)
        if i:
            nav += f'<a href="{slugs[i-1]}.html" rel="prev">Предыдущий оригинал</a>'
        if i + 1 < len(slugs):
            nav += f'<a href="{slugs[i+1]}.html" rel="next">Следующий оригинал</a>'
        page = page_prefix + f'''        <main id="maintext" class="article-page original-page">
            <nav class="breadcrumbs" aria-label="Хлебные крошки"><a href="../index.htm">Научные труды</a> / <a href="../index.htm#translations">Мои переводы</a> / Оригинал</nav>
            <h1 lang="en">{escape(title)}</h1>
            <div class="article-meta">{meta_soup}<p>Локальная копия полного текста на английском языке. Изменения: оформление и пути ссылок и иллюстраций адаптированы для этого сайта; язык оригинала сохранён.</p></div>
            <nav class="article-pager" aria-label="Перевод и первоисточники"><a href="../translations/{slug}.htm">Читать перевод</a>{source_links}</nav>
            <nav class="article-contents" aria-label="Содержание оригинала"><strong>Содержание оригинала</strong><ol lang="en">{''.join(toc)}</ol></nav>
            <article lang="en" aria-label="Полный текст оригинала">{''.join(body)}</article>
            <nav class="article-pager" aria-label="Навигация по оригиналам">{nav}</nav>
''' + suffix
        (OUT / f'{slug}.html').write_text(page)
        manifest.append({'slug': slug, 'title': title, 'html': f'{slug}.html',
                         'translation': f'../translations/{slug}.htm',
                         'sources': [{'url': url, 'sha256': digest} for url, _, digest in docs],
                         'figures': sum(len(doc.select('img')) for _, doc, _ in docs)})
    (OUT / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    print(f'Imported {len(manifest)} originals, {len(assets)} illustrations')


if __name__ == '__main__':
    main()
