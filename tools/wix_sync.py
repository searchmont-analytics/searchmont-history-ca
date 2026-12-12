"""Bring this site up to date with www.searchmonthistory.ca (the Wix site).

    python tools/wix_sync.py [--summary FILE] [--no-ocr]

What it does:
  1. Reads every page of the Wix site (topics, sections, slideshows, captions, photos, films).
  2. Downloads photos/films that are new; turns kiosk QR codes into the newspaper article they point to.
  3. Reads the text in new images (OCR).
  4. Writes data/site.json, keeping what was added here: corrected image text, "links" cards, page addresses.
  5. Rebuilds the pages (build.py) and writes a summary of what changed.

The Wix site is treated as the source for topics, sections, captions and photos.
data/media-cache.json remembers which images were already checked so they aren't processed again.
"""
import argparse
import concurrent.futures as cf
import gzip
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
WIX = 'https://www.searchmonthistory.ca'
UA = {'User-Agent': 'Mozilla/5.0 (compatible; searchmont-history-sync)', 'Accept-Encoding': 'gzip'}

# Topic names and page addresses chosen for the new site (Wix names/addresses are used for anything new).
TOPIC_TITLES = {'townsite': 'The Townsite', 'citizens': 'Our Citizens', 'dams': 'Logging Dams',
                'lumber': 'Lumber Industry', 'neighbours': 'Our Neighbours', 'recreation': 'Community & Recreation',
                'railway': 'The Railway', 'naturalresources': 'Natural Resources'}
SLUG = {'citizens/copy-of-bob-beck': 'prominent-citizens', 'recreation/copy-of-hockey': 'automobile',
        'neighbours/gaudette': 'glendale', 'neighbours/belleview': 'bellevue'}
TITLE_FIX = {'Dam construction': 'Dam Construction'}
# Decorative backgrounds on the Wix pages (blank textures, the generic masthead, the background map)
DECOR = {'c82a42_ce2b1e4e221b4dcb958b5313da1d3984~mv2.jpg', 'c82a42_9bf452245e984abdb916888f1e24758c~mv2.jpg',
         'c82a42_e06a9837538443b4a6df319ce2cb5510~mv2.jpg', 'c82a42_10af758808c54b0a9fb031afdc9a9cc7~mv2.jpg',
         '6a68de_5a83e982489548cfb3406992f61d7559~mv2.jpg', '6a68de_35acaa8596be48dc84cf37381d0b37aa~mv2.jpg',
         'c82a42_ee95050b061e4c86bc6461c3eae7126f~mv2.jpg', 'c82a42_23bbecf7c2aa4a02b47e13e85638bf66~mv2.jpg',
         'c82a42_cbd920960cc142a9b26f150ae58132f2~mv2.jpg'}


def log(*a):
    print(*a, flush=True)


def get(url, binary=False, tries=4):
    for i in range(tries):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120)
            b = r.read()
            if r.headers.get('Content-Encoding') == 'gzip':
                b = gzip.decompress(b)
            return b if binary else b.decode('utf-8', 'ignore')
        except urllib.error.HTTPError as e:
            if e.code in (403, 404) or i == tries - 1:
                raise
        except Exception:
            if i == tries - 1:
                raise
        time.sleep(3 * (i + 1))


def local_name(uri):
    return re.sub(r'~mv2', '', uri).rsplit('.', 1)[0] + '.jpg'


def text_of(h):
    h = re.sub(r'<br\s*/?>', '\n', h)
    h = re.sub(r'</(p|h\d|li|div)>', '\n', h)
    t = html.unescape(re.sub(r'<[^>]+>', '', h)).replace('​', '')
    out = []
    for l in (re.sub(r'[ \t\xa0]+', ' ', l).strip() for l in t.split('\n')):
        if l or (out and out[-1]):
            out.append(l)
    return '\n'.join(out).strip()


# ---------------------------------------------------------------- read the Wix site
class WixPage:
    def __init__(self, path):
        self.path = path
        self.html = get(f'{WIX}/{path}')
        urls = sorted({u.replace('&amp;', '&').replace('\\u0026', '&') for u in
                       re.findall(r'https://siteassets\.parastorage\.com/pages/pages/thunderbolt[^"]+', self.html)})
        self.comps, self.props = {}, {}
        for u in urls:
            if 'thunderbolt-features' not in u: continue
            d = json.loads(get(u))
            self.comps.update(d['structure']['components'])
            self.props.update(d['props']['render']['compProps'])

    def menus(self):
        out = []
        for k, v in self.comps.items():
            if v.get('componentType') == 'StylableHorizontalMenu':
                items = [(it.get('label', '').strip(), ((it.get('link') or {}).get('href') or '').replace(WIX, '').strip('/'))
                         for it in self.props.get(k, {}).get('items', [])]
                out.append(items)
        return out

    def blocks(self, root):
        """Page content in reading order: text, image, video and slideshow blocks; plus background 'heroes'."""
        heroes = []

        def bg(cid):
            fl = self.props.get(cid, {}).get('fillLayers') or {}
            im = fl.get('image') or fl.get('backgroundImage') or {}
            return im if im.get('uri') else None

        def walk(cid, out):
            n = self.comps.get(cid, {}); t = n.get('componentType'); p = self.props.get(cid, {})
            if t in ('StylableHorizontalMenu', 'DropDownMenu', 'HeaderContainer', 'FooterContainer'):
                return
            b = bg(cid)
            if b and b['uri'] not in DECOR:
                if t in ('Column', 'ClassicSection'):
                    heroes.append(b['uri'])
                elif t == 'SlideShowSlide':
                    out.append({'type': 'image', 'uri': b['uri'], 'alt': '', 'w': b.get('width'), 'h': b.get('height'), 'bg': True})
            if t == 'SlideShowContainer':
                show = {'type': 'slideshow', 'slides': []}
                for ch in n.get('components', []):
                    sl = []; walk(ch, sl)
                    if sl: show['slides'].append(sl)
                out.append(show); return
            if t == 'MediaPlayer':
                v = (p.get('fillLayers') or {}).get('video') or {}
                vi = v.get('videoInfo') or {}
                q = sorted(vi.get('qualities', []), key=lambda x: int(re.sub(r'\D', '', x['quality']) or 0))
                q = [x for x in q if int(re.sub(r'\D', '', x['quality']) or 0) <= 720] or q
                if q:
                    vid = vi.get('videoId') or q[-1]['url'].split('video/', 1)[-1].split('/')[0]
                    out.append({'type': 'video', 'id': vid, 'src': 'https://video.wixstatic.com/' + q[-1]['url'],
                                'poster': (v.get('posterImageInfo') or {}).get('uri'),
                                'w': vi.get('videoWidth'), 'h': vi.get('videoHeight')})
                return
            if t == 'WRichText':
                tx = text_of(p.get('html', ''))
                if tx: out.append({'type': 'text', 'text': tx, 'heading': bool(re.match(r'\s*<h[1-3]', p.get('html', '')))})
            elif t in ('WPhoto', 'ImageX', 'Image'):
                uri = p.get('uri') or (p.get('image') or {}).get('uri')
                if uri and uri not in DECOR:
                    alt = p.get('alt') or ''
                    if re.match(r'^[0-9a-f]{6}_[0-9a-f]{32}', alt): alt = ''
                    out.append({'type': 'image', 'uri': uri, 'alt': alt, 'w': p.get('width'), 'h': p.get('height')})
            for ch in n.get('components', []):
                walk(ch, out)

        out = []
        walk(root, out)
        return out, heroes


def read_wix():
    home = WixPage('')
    page_list = {}
    for m in re.finditer(r'\{[^{}]*"pageJsonFileName":"[^"]+"[^{}]*\}', home.html):
        o = json.loads(m.group(0))
        page_list[o['pageId']] = o
    main_id = re.search(r'"mainPageId":"(\w+)"', home.html).group(1)
    by_path = {(o.get('pageFullPath') or o.get('pageUriSEO')): o for pid, o in page_list.items() if pid != main_id}
    log(f'Wix lists {len(page_list)} pages')

    main_menu = next((m for m in home.menus() if any(h == '' for _, h in m)), [])
    topic_paths = []
    for label, href in main_menu:
        if href and '/' not in href and any(p.startswith(href + '/') for p in by_path):
            topic_paths.append((href, label))
    # topics that exist but are missing from the menu
    for p in sorted(by_path):
        top = p.split('/')[0]
        if '/' in p and top in by_path and top not in [t for t, _ in topic_paths]:
            topic_paths.append((top, by_path[top]['title']))

    site = {'topics': []}
    pages_read = {'': (home, main_id)}
    for tpath, label in topic_paths:
        tp = WixPage(tpath)
        pages_read[tpath] = (tp, by_path[tpath]['pageId'])
        sub = next((m for m in tp.menus() if m and all(h.startswith(tpath + '/') for _, h in m if h)), [])
        order = [h for _, h in sub if h in by_path]
        order += sorted(p for p in by_path if p.startswith(tpath + '/') and p not in order)
        site['topics'].append({'path': tpath, 'label': label, 'pages': order})
        for sp in order:
            pages_read[sp] = (WixPage(sp), by_path[sp]['pageId'])
        log(f'  {tpath}: {len(order)} sections')
    return site, pages_read, by_path


# ---------------------------------------------------------------- turn Wix content into site.json
def build_data(site, pages_read, by_path, old):
    media_jobs = {}   # local file -> (wix uri, w, h)
    videos = {}       # id -> url

    def img(uri, w, h):
        media_jobs[local_name(uri)] = (uri, w, h)
        return local_name(uri)

    def items(raw):
        real = [x for x in raw if x['type'] == 'image' and not x.get('bg')]
        out, caps = [], []
        for x in raw:
            if x['type'] == 'text':
                caps.append(x['text'])
            elif x['type'] == 'image':
                if x.get('bg') and real: continue
                out.append({'src': img(x['uri'], x['w'], x['h']), 'w': x['w'], 'h': x['h'], 'alt': x['alt']})
            elif x['type'] == 'video':
                videos[x['id']] = x['src']
                poster = img(x['poster'], x['w'], x['h']) if x.get('poster') else None
                out.append({'video': x['id'], 'poster': poster, 'w': x['w'], 'h': x['h']})
        caption = re.sub(r'\n*\s*Scan (the )?QR code[^\n]*', '', '\n\n'.join(caps), flags=re.I).strip()
        return out, caption

    def story_page(path):
        page, pid = pages_read[path]
        blocks, heroes = page.blocks(pid)
        title, intro, stories = None, [], []
        for b in blocks:
            if b['type'] == 'text':
                if title is None and b['heading']: title = b['text']
                else: intro.append(b['text'])
            elif b['type'] == 'slideshow':
                for sl in b['slides']:
                    m, cap = items(sl)
                    if m or cap: stories.append({'caption': cap, 'media': m})
            else:
                m, cap = items([b])
                if m: stories.append({'caption': cap, 'media': m})
        return title, intro, stories, heroes, blocks

    old_topics = {t['id']: t for t in old.get('topics', [])}
    data = {'topics': []}
    for t in site['topics']:
        tid = t['path']
        _, t_intro, _, heroes, _ = story_page(tid)
        ot = old_topics.get(tid, {})
        old_pages = {p['id']: p for p in ot.get('pages', [])}
        topic = {'id': tid, 'title': TOPIC_TITLES.get(tid) or re.sub(r'\s+with film$', '', t['label'], flags=re.I).strip(),
                 'intro': t_intro, 'hero': img(heroes[0], 1650, 800) if heroes else None, 'pages': []}
        if ot.get('links'): topic['links'] = ot['links']
        for sp in t['pages']:
            title, intro, stories, _, _ = story_page(sp)
            pid = SLUG.get(sp, sp.split('/', 1)[1].replace('/', '-'))
            name = re.sub(r'\s+with film$', '', by_path[sp]['title'], flags=re.I).strip()
            page = {'id': pid, 'title': TITLE_FIX.get(name, name), 'heading': title, 'intro': intro, 'stories': stories}
            if old_pages.get(pid, {}).get('links'): page['links'] = old_pages[pid]['links']
            topic['pages'].append(page)
        data['topics'].append(topic)

    _, _, _, heroes, blocks = story_page('')
    data['home'] = {'hero': img(heroes[0], 1650, 800) if heroes else old['home']['hero'],
                    'images': [img(b['uri'], b['w'], b['h']) for b in blocks if b['type'] == 'image']}
    if old.get('home', {}).get('links'): data['home']['links'] = old['home']['links']
    return data, media_jobs, videos


def all_media(data):
    for t in data['topics']:
        for p in t['pages']:
            for s in p['stories']:
                for m in s['media']:
                    yield p, s, m


# ---------------------------------------------------------------- downloads, QR codes, blanks
def download(media_jobs, videos, cache):
    os.makedirs(os.path.join(ROOT, 'images'), exist_ok=True)
    os.makedirs(os.path.join(ROOT, 'thumbs'), exist_ok=True)
    os.makedirs(os.path.join(ROOT, 'video'), exist_ok=True)
    jobs = []
    for name, (uri, w, h) in media_jobs.items():
        if cache.get(name, {}).get('qr') or cache.get(name, {}).get('blank'):
            continue   # already known to be a QR code / blank: no need to download again
        stem = name.rsplit('.', 1)[0]
        jobs.append((f'https://static.wixstatic.com/media/{uri}/v1/fit/w_2000,h_2000,q_85/{stem}.jpg', os.path.join(ROOT, 'images', name)))
        jobs.append((f'https://static.wixstatic.com/media/{uri}/v1/fit/w_640,h_640,q_80/{stem}.jpg', os.path.join(ROOT, 'thumbs', name)))
    for vid, url in videos.items():
        jobs.append((url, os.path.join(ROOT, 'video', vid + '.mp4')))
    todo = [(u, d) for u, d in jobs if not (os.path.exists(d) and os.path.getsize(d) > 0)]
    failed = []

    def fetch(u, d):
        data = get(u, binary=True)
        open(d, 'wb').write(data)

    with cf.ThreadPoolExecutor(6) as ex:
        futs = {ex.submit(fetch, u, d): (u, d) for u, d in todo}
        for f in cf.as_completed(futs):
            try: f.result()
            except Exception as e: failed.append((os.path.basename(futs[f][1]), str(e)))
    log(f'Downloaded {len(todo) - len(failed)} new files' + (f', {len(failed)} failed' if failed else ''))
    return {os.path.basename(d) for _, d in failed}


def inspect_new_images(data, cache):
    """For images not seen before: is it a blank background, or a kiosk QR code pointing to an article?"""
    import cv2
    import numpy as np
    det = cv2.QRCodeDetector()
    for _, _, m in list(all_media(data)):
        name = m.get('src')
        if not name or name in cache: continue
        path = os.path.join(ROOT, 'images', name)
        img = cv2.imread(path)
        entry = {'qr': '', 'blank': False}
        if img is not None:
            g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            entry['blank'] = bool(g.std() < 6)
            h, w = g.shape
            if 0.6 < w / h < 1.6 and np.mean((g < 60) | (g > 195)) > 0.9:
                txt, _, _ = det.detectAndDecode(img)
                if not txt:
                    txt, _, _ = det.detectAndDecode(cv2.resize(img, (800, int(800 * h / w))))
                if txt and 'static.wixstatic.com/media/' in txt:
                    entry['qr'] = txt.split('/media/')[1].split('/')[0]
        cache[name] = entry


def apply_qr_and_blanks(data, cache, media_jobs):
    for t in data['topics']:
        for p in t['pages']:
            for s in p['stories']:
                new = []
                for m in s['media']:
                    c = cache.get(m.get('src'), {})
                    if c.get('blank'):
                        continue
                    if c.get('qr'):
                        art = c['qr']
                        media_jobs[local_name(art)] = (art, None, None)
                        new.append({'src': local_name(art), 'w': None, 'h': None, 'alt': 'Full newspaper article', 'article': True})
                        continue
                    new.append(m)
                s['media'] = new
            p['stories'] = [s for s in p['stories'] if s['media'] or s['caption']]


def fill_sizes(data):
    import cv2
    for _, _, m in all_media(data):
        if 'src' in m and not (m.get('w') and m.get('h')):
            im = cv2.imread(os.path.join(ROOT, 'images', m['src']))
            if im is not None:
                m['h'], m['w'] = im.shape[:2]


def download_large_banners(data, media_jobs):
    """Banner photos are cropped on the page; keep a bigger copy for the viewer when Wix has one."""
    import cv2
    os.makedirs(os.path.join(ROOT, 'large'), exist_ok=True)
    heroes = {data['home']['hero']} | {t['hero'] for t in data['topics'] if t.get('hero')}
    for name in heroes:
        dest = os.path.join(ROOT, 'large', name)
        if name not in media_jobs or os.path.exists(dest):
            continue
        uri, stem = media_jobs[name][0], name.rsplit('.', 1)[0]
        try:
            big = get(f'https://static.wixstatic.com/media/{uri}/v1/fit/w_4000,h_4000,q_85/{stem}.jpg', binary=True)
        except Exception as ex:
            log(f'  could not download a large copy of {name}: {ex}'); continue
        open(dest, 'wb').write(big)
        a, b = cv2.imread(dest), cv2.imread(os.path.join(ROOT, 'images', name))
        if a is None or b is None or a.shape[0] * a.shape[1] <= 1.05 * b.shape[0] * b.shape[1]:
            os.remove(dest)   # no bigger than the normal copy
    for f in os.listdir(os.path.join(ROOT, 'large')):
        if f not in heroes:
            os.remove(os.path.join(ROOT, 'large', f))


# ---------------------------------------------------------------- OCR
def add_text(data, old, cache, run_ocr):
    old_text = {m['src']: m['text'] for _, _, m in all_media(old) if m.get('text')}
    need = sorted({m['src'] for _, _, m in all_media(data) if 'src' in m and m['src'] not in old_text
                   and 'ocr' not in cache.get(m['src'], {})})
    if need and run_ocr:
        import ocr_text
        log(f'Reading text in {len(need)} new images…')
        for name in need:
            path = os.path.join(ROOT, 'images', name)
            if os.path.exists(path):
                text, conf = ocr_text.read_image(path)
                cache.setdefault(name, {})['ocr'] = {'text': text, 'conf': conf}
    elif need:
        log(f'{len(need)} new images not read (--no-ocr)')

    new_ocr = {n: cache[n]['ocr'] for n in need if cache.get(n, {}).get('ocr')}
    cleaner = None
    if new_ocr:
        import ocr_text
        captions = [s['caption'] for _, s, _ in all_media(data)]
        cleaner = ocr_text.Cleaner(captions, list(old_text.values()) + [v['text'] for v in new_ocr.values()],
                                   os.path.join(ROOT, '.cache'))
    added = 0
    for _, _, m in all_media(data):
        if 'src' not in m: continue
        if m['src'] in old_text:
            m['text'] = old_text[m['src']]           # keep existing (possibly hand-corrected) text
        elif m['src'] in new_ocr and cleaner:
            o = new_ocr[m['src']]
            cleaned = cleaner.clean(o['text']) if o['text'] else ''
            if cleaned and cleaner.keep(cleaned, o['conf']):
                m['text'] = cleaned; added += 1
    return added


# ---------------------------------------------------------------- summary of changes
def summarize(old, new):
    def index(d):
        out = {}
        for t in d.get('topics', []):
            for p in t['pages']:
                out[f"{t['id']}/{p['id']}"] = (t['title'], p)
        return out
    a, b = index(old), index(new)
    lines = []
    for k in b:
        if k not in a:
            lines.append(f"- **New section:** {b[k][0]} › {b[k][1]['title']} ({sum(len(s['media']) for s in b[k][1]['stories'])} photos/films)")
    for k in a:
        if k not in b:
            lines.append(f"- **Section no longer on Wix:** {a[k][0]} › {a[k][1]['title']} (removed here too)")
    for k in b:
        if k not in a: continue
        po, pn = a[k][1], b[k][1]
        src = lambda p: [m.get('src') or m.get('video') for s in p['stories'] for m in s['media']]
        so, sn = src(po), src(pn)
        added = [x for x in sn if x not in so]; removed = [x for x in so if x not in sn]
        caps_o = {s['caption'] for s in po['stories']}; caps_n = {s['caption'] for s in pn['stories']}
        bits = []
        if added: bits.append(f"{len(added)} new photo{'s' if len(added) != 1 else ''}/film{'s' if len(added) != 1 else ''}")
        if removed: bits.append(f"{len(removed)} removed")
        changed_caps = len(caps_n - caps_o)
        if changed_caps: bits.append(f"{changed_caps} new or changed caption{'s' if changed_caps != 1 else ''}")
        if po['title'] != pn['title'] or po.get('intro') != pn.get('intro') or po.get('heading') != pn.get('heading'):
            bits.append('title or introduction changed')
        if not bits and so != sn: bits.append('photos reordered')
        if bits:
            lines.append(f"- **{b[k][0]} › {pn['title']}:** " + ', '.join(bits))
    if old.get('home', {}).get('images') != new['home']['images'] or old.get('home', {}).get('hero') != new['home']['hero']:
        lines.append('- **Home page:** logo, event posters or main photo changed')
    for t in new['topics']:
        ot = next((x for x in old.get('topics', []) if x['id'] == t['id']), None)
        if ot is None:
            lines.append(f"- **New topic:** {t['title']}")
        elif ot.get('intro') != t.get('intro') or ot.get('hero') != t.get('hero'):
            lines.append(f"- **{t['title']} (topic page):** introduction or main photo changed")
    return lines


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--summary', help='write a Markdown summary of the changes to this file')
    ap.add_argument('--no-ocr', action='store_true', help="don't read text in new images")
    args = ap.parse_args()

    site_path = os.path.join(ROOT, 'data', 'site.json')
    cache_path = os.path.join(ROOT, 'data', 'media-cache.json')
    old = json.load(open(site_path, encoding='utf-8'))
    if os.path.exists(cache_path):
        cache = json.load(open(cache_path, encoding='utf-8'))
    else:   # first run: everything already on the site has been checked and read
        cache = {m['src']: {'qr': '', 'blank': False, 'ocr': 'done'} for _, _, m in all_media(old) if 'src' in m}

    site, pages_read, by_path = read_wix()
    data, media_jobs, videos = build_data(site, pages_read, by_path, old)

    # safety net: if the Wix site looks broken or empty, change nothing
    n_old = sum(1 for _ in all_media(old)); n_new = sum(1 for _ in all_media(data))
    if not data['topics'] or n_new < 0.6 * n_old:
        sys.exit(f'Wix returned much less content than before ({n_new} vs {n_old} photos/films). Nothing changed.')

    failed = download(media_jobs, videos, cache)
    inspect_new_images(data, cache)
    apply_qr_and_blanks(data, cache, media_jobs)
    failed |= download(media_jobs, {}, cache)   # article images behind new QR codes
    for _, s, m in all_media(data):
        if m.get('src') in failed:
            log(f"  could not download {m['src']} (left out)")
    for t in data['topics']:
        for p in t['pages']:
            for s in p['stories']:
                s['media'] = [m for m in s['media'] if m.get('src') not in failed]
    fill_sizes(data)
    download_large_banners(data, media_jobs)
    added = add_text(data, old, cache, not args.no_ocr)

    changes = summarize(old, data)
    os.makedirs(os.path.dirname(site_path), exist_ok=True)
    json.dump(data, open(site_path, 'w', encoding='utf-8', newline='\n'), ensure_ascii=False, indent=1)
    json.dump(cache, open(cache_path, 'w', encoding='utf-8', newline='\n'), ensure_ascii=False, indent=1, sort_keys=True)

    # remove files nothing uses any more (they stay in the git history)
    used = {m.get('src') for _, _, m in all_media(data)} | {m.get('poster') for _, _, m in all_media(data)}
    used |= {t['hero'] for t in data['topics']} | {data['home']['hero']} | set(data['home']['images'])
    used |= {k.get('image') for x in [data['home']] + data['topics'] + [p for t in data['topics'] for p in t['pages']]
             for k in x.get('links', [])}
    used_v = {m['video'] + '.mp4' for _, _, m in all_media(data) if 'video' in m}
    removed = 0
    for d, keep in (('images', used), ('thumbs', used), ('video', used_v)):
        for f in os.listdir(os.path.join(ROOT, d)):
            if f not in keep:
                os.remove(os.path.join(ROOT, d, f)); removed += 1

    subprocess.run([sys.executable, os.path.join(ROOT, 'build.py')], check=True)

    log('\nChanges:' if changes else '\nNo content changes on the Wix site.')
    for l in changes: log(l)
    if args.summary:
        body = ['Updates found on [searchmonthistory.ca](https://www.searchmonthistory.ca/) by the daily check.', '']
        body += changes or ['- Only small technical changes (no new content).']
        if added: body += ['', f'Text was read from {added} new image{"s" if added != 1 else ""}; please skim it for errors.']
        body += ['', 'Merge this pull request to publish the changes on the website. '
                     'Close it to skip them (the next check will offer them again).']
        open(args.summary, 'w', encoding='utf-8').write('\n'.join(body) + '\n')


if __name__ == '__main__':
    main()
