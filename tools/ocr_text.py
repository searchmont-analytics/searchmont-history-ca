"""Read text from images (OCR) and tidy it up.

- read_image(path)        -> (text, confidence)   reading order rebuilt for multi-column newspaper pages
- Cleaner(...).clean(t)   -> tidied text           fixes run-together words, hyphenated line breaks, spacing
- Cleaner(...).keep(t, c) -> bool                  False for gibberish (handwriting, drawings, stray letters)
"""
import collections
import gzip
import os
import re
import statistics
import unicodedata

_engine = None


def _ocr():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


# ---------------------------------------------------------------- reading order
def _lines(boxes):
    lines, cur, last = [], [], None
    for b in sorted(boxes, key=lambda b: b['ym']):
        if last is not None and abs(b['ym'] - last) > b['h'] * 0.6:
            lines.append(cur); cur = []
        cur.append(b); last = b['ym']
    if cur: lines.append(cur)
    return [' '.join(x['t'] for x in sorted(l, key=lambda x: x['x0'])) for l in lines]


def _overlap(a0, a1, b0, b1):
    return max(0, min(a1, b1) - max(a0, b0))


def render(result):
    """OCR word boxes -> text. Headlines spanning several columns cut the page into bands;
    inside a band, columns are read left to right, each top to bottom."""
    boxes = []
    for pts, t, c in result or []:
        if not t.strip(): continue
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        boxes.append({'x0': min(xs), 'x1': max(xs), 'ym': (min(ys) + max(ys)) / 2, 'h': max(ys) - min(ys),
                      'w': max(xs) - min(xs), 't': t.strip(), 'c': float(c)})
    if not boxes: return '', 0.0
    score = sum(b['c'] * len(b['t']) for b in boxes) / sum(len(b['t']) for b in boxes)
    mw = statistics.median(b['w'] for b in boxes)

    cols = []
    for b in sorted([b for b in boxes if b['w'] <= 1.7 * mw], key=lambda b: b['x0']):
        for c in cols:
            if _overlap(b['x0'], b['x1'], c['x0'], c['x1']) > 0.5 * min(b['w'], c['x1'] - c['x0']):
                c['x0'] = min(c['x0'], b['x0']); c['x1'] = max(c['x1'], b['x1']); c['b'].append(b); break
        else:
            cols.append({'x0': b['x0'], 'x1': b['x1'], 'b': [b]})
    spans = []
    for b in boxes:
        if b['w'] <= 1.7 * mw: continue
        hit = [c for c in cols if _overlap(b['x0'], b['x1'], c['x0'], c['x1']) > 0.3 * (c['x1'] - c['x0'])]
        if len(hit) >= 2: spans.append(b)
        elif hit: hit[0]['b'].append(b)
        elif cols: max(cols, key=lambda c: _overlap(b['x0'], b['x1'], c['x0'], c['x1']))['b'].append(b)
        else: cols.append({'x0': b['x0'], 'x1': b['x1'], 'b': [b]})
    for i, c in enumerate(cols):
        for b in c['b']: b['col'] = i
    order = sorted(range(len(cols)), key=lambda i: cols[i]['x0'])

    out, lo, prev_ym = [], -1e9, None
    for cut in sorted(spans, key=lambda b: b['ym']) + [None]:
        hi = cut['ym'] if cut else 1e9
        band = [b for b in boxes if 'col' in b and lo <= b['ym'] < hi]
        for i in order:
            seg = [b for b in band if b['col'] == i]
            if seg: out.append('\n'.join(_lines(seg)))
        if cut:
            if out and out[-1].startswith('\x00') and prev_ym is not None and abs(prev_ym - cut['ym']) < cut['h'] * 0.6:
                out[-1] += ' ' + cut['t']
            else:
                out.append('\x00' + cut['t'])
            prev_ym = cut['ym']
        lo = hi
    text = unicodedata.normalize('NFKC', '\n\n'.join(x.lstrip('\x00') for x in out))
    return text, round(score, 3)


def read_image(path):
    result, _ = _ocr()(path)
    return render(result)


# ---------------------------------------------------------------- clean-up
LOCAL_NAMES = ['searchmont', 'goulais', 'algoma', 'whitman', 'wabos', 'glendale', 'sundstrom', 'achigan', 'sault',
               'ste', 'marie', 'hodgins', 'clergue', 'bellevue', 'northland', 'heyden', 'havilland', 'lumber',
               'sawmill', 'kilns', 'charcoal', 'logging', 'railway', 'hudson']
NAME_PREFIX = {'mc', 'mac', 'la', 'le', 'de', 'du', 'van', 'von', 'di', 'da', 'st', 'o'}


class Cleaner:
    def __init__(self, captions, ocr_texts, workdir):
        import wordninja
        wl = os.path.join(os.path.dirname(wordninja.__file__), 'wordninja', 'wordninja_words.txt.gz')
        if not os.path.exists(wl):
            wl = os.path.join(os.path.dirname(wordninja.__file__), 'wordninja_words.txt.gz')
        default = gzip.open(wl, 'rt').read().split()
        eng = set(default[:60000])
        local = collections.Counter()
        for c in captions:
            local.update(w.lower() for w in re.findall(r'[A-Za-z]{3,}', c))
        names = collections.Counter()
        for t in ocr_texts:   # capitalised words seen often in clippings are probably local names
            names.update(w.lower() for w in re.findall(r'\b[A-Z][a-z]{3,12}\b', t) if w.lower() not in eng)
        local.update({w: c for w, c in names.items() if c >= 3})
        local.update({w: 50 for w in LOCAL_NAMES})
        local_words = [w for w, c in local.most_common() if c >= 2 and len(w) >= 3]
        os.makedirs(workdir, exist_ok=True)
        lm_path = os.path.join(workdir, 'vocab.txt.gz')
        with gzip.open(lm_path, 'wt') as f:
            f.write('\n'.join(dict.fromkeys(local_words + default)))
        self.lm = wordninja.LanguageModel(lm_path)
        self.known = set(local_words) | set(default[:50000])
        self.common = {w for w in default[:25000] if len(w) >= 2 or w in ('a', 'i')}

    def _split(self, tok):
        if len(tok) < 5 or tok.lower() in self.known or not tok.isalpha():
            return tok
        if tok[0].isupper() and tok[1:].islower() and len(tok) < 10:
            return tok   # probably a surname (Gagnon)
        parts = self.lm.split(tok)
        if len(parts) < 2 or any(len(x) < 2 and x.lower() not in ('a', 'i') for x in parts):
            return tok
        if len(tok) < 9 and not all(x.lower() in self.common for x in parts):
            return tok
        if tok.isupper():
            return ' '.join(x.upper() for x in parts)
        out, i = [], 0
        for x in parts:
            out.append(tok[i:i + len(x)]); i += len(x)
        return ' '.join(out)

    def _camel(self, m):
        left, right = m.group(1), m.group(2)
        word = re.search(r'[A-Za-z]+$', left).group(0)
        if word.lower() in self.known and word.lower() not in NAME_PREFIX:
            return left + ' ' + right
        return m.group(0)

    def clean(self, text):
        t = unicodedata.normalize('NFKC', text).replace('—', '-')
        t = re.sub(r'(\w)[-­]\n(\w)', r'\1\2', t)                     # re-join hyphenated line breaks
        t = re.sub(r'([,;:])(?=[A-Za-z])', r'\1 ', t)                       # space after comma
        t = re.sub(r'(?<=[a-z]{2})\.(?=[A-Z][a-z])', '. ', t)               # week.Some -> week. Some
        t = re.sub(r'(?<=\b[A-Z])\.(?=[A-Z][a-z]{2,})', '. ', t)            # J.Seer -> J. Seer
        t = re.sub(r'([A-Za-z]*[a-z])([A-Z][a-z]{2,})', self._camel, t)     # ofThessalon -> of Thessalon
        t = re.sub(r'(?<=[a-z])(\d{4})\b', r' \1', t)                       # in1971 -> in 1971
        t = re.sub(r'\b(Mr|Mrs|Dr|St|Co)\.(?=[A-Z])', r'\1. ', t)           # Mr.Smith -> Mr. Smith
        t = re.sub(r'[A-Za-z]{5,}', lambda m: self._split(m.group(0)), t)
        t = re.sub(r'\bata\b', 'at a', t)
        t = re.sub(r'\b([A-Z][a-z]{2,8})(\d{1,2})(1[89]\d\d)\b', r'\1 \2 \3', t)   # June281930 -> June 28 1930
        t = re.sub(r'\b([A-Z][a-z]+)(\d{1,2})\b', r'\1 \2', t)              # June28 -> June 28
        blocks = []
        for block in t.split('\n\n'):   # flow lines into paragraphs; headlines stay on their own line
            lines = [l.strip() for l in block.split('\n') if l.strip()]
            if not lines: continue
            width = max(len(l) for l in lines)
            paras, cur = [], ''
            for l in lines:
                if l.isupper() and len(l) < 60:
                    if cur: paras.append(cur); cur = ''
                    paras.append(l); continue
                cur = (cur + ' ' + l).strip()
                if l.endswith(('.', '!', '?', '"', ':')) and len(l) < 0.7 * width:
                    paras.append(cur); cur = ''
            if cur: paras.append(cur)
            blocks.append('\n'.join(paras))
        return '\n\n'.join(blocks).strip()

    def keep(self, cleaned, confidence):
        """Only keep text that is mostly real words (skips handwriting, drawings and stray letters)."""
        words = re.findall(r'[A-Za-z]{3,}', cleaned)
        if len(words) < 12 or confidence < 0.75:
            return False
        lines = [l for l in cleaned.split('\n') if l.strip()]
        if sum(1 for l in lines if len(l.split()) >= 5) < 0.3 * len(lines):
            return False   # mostly scattered labels (maps, plans), not readable text
        return sum(1 for w in words if w.lower() in self.known) / len(words) >= 0.7
