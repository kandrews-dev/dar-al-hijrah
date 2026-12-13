# -*- coding: utf-8 -*-
"""Regenerate the printable vocabulary lists from the lessons themselves.

  pages/arabic/vocab-print-book1.html   Vocab 1-9    one row per flashcard
  pages/arabic/vocab-print-book2.html   Vocab 10-24  one row per flashcard
  pages/arabic/vocab-print-book3.html   Vocab 25-40  every table of the unit, in
                                                     lesson order, then any
                                                     flashcard not already listed

Only each sheet's <tbody> and its "N lessons · M words" count are rewritten,
plus the matching count on vocab-print-index.html. Books 1-2 print the
transliteration their cards carry; Book 3 teaches without it, so prints none.

Run it after any vocab lesson is rebuilt -- the sheets are static pages and do
not update themselves.

  python _printsheets.py              dry run: report what would change
  python _printsheets.py --write
  python _printsheets.py --selftest   seeded lessons: the card reader and every
                                      Book 3 table kind must read correctly, and an
                                      unknown table header must fail loudly
"""
import io, os, re, sys

sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.abspath(__file__))
D = os.path.join(ROOT, 'pages', 'arabic')
BOOKS = {1: range(1, 10), 2: range(10, 25), 3: range(25, 41)}
IND = '            '

UNIT = IND + '<tr class="print-sheet-unit-row"><td colspan="3">Vocab {n} · <span style="font-family:var(--font-arabic)">{ar}</span> — {en}</td></tr>'
SUB = IND + '<tr class="print-sheet-sub-row"><td colspan="3"><span style="font-family:var(--font-arabic)">{ar}</span>{en}</td></tr>'
ROW = IND + '<tr><td class="col-ar">{ar}</td><td>{en}</td><td style="width:70px"></td></tr>'
TR = ' <span style="color:var(--ink-faint);font-style:italic">({t})</span>'

HAR = re.compile('[\u064B-\u0652\u0670\u0640]')


def bare(t):
    """Arabic with vowels, tatweel, hamza-seats and punctuation folded away -- for 'is this already listed?'."""
    t = HAR.sub('', t)
    for a, b in (('أ', 'ا'), ('إ', 'ا'), ('آ', 'ا'), ('ٱ', 'ا'), ('ى', 'ي'), ('ة', 'ه')):
        t = t.replace(a, b)
    return ' '.join(re.sub(r'[·،,؟?!.:«»()\-–—]', ' ', t).split())


def text(cell):
    """A table cell as one line of HTML text: tags dropped, entities kept as written."""
    return ' '.join(re.sub(r'<[^>]+>', ' ', cell).split())


def lesson_file(n):
    hits = [f for f in os.listdir(D) if re.match(r'vocab-%02d-.*\.html$' % n, f)]
    assert len(hits) == 1, ('vocab-%02d' % n, hits)
    return hits[0]


def titles(src, f):
    ar = re.search(r'<p class="lesson-title-ar">(.*?)</p>', src, re.S)
    en = re.search(r'<p class="lesson-title-en">(.*?)</p>', src, re.S)
    assert ar and en, ('no lesson title', f)
    return text(ar.group(1)), text(en.group(1)).replace('&amp;', '&')


def cards(src):
    """(arabic, english, translit) per flashcard. The Arabic comes from the card's
    visible face, not its data-ar: the 2026-10 ḥarakāt pass vowelled the faces
    and left the attributes bare."""
    out = []
    starts = [m for m in re.finditer(r'<div class="vocab-card"([^>]*)>', src)]
    for i, m in enumerate(starts):
        a = dict(re.findall(r'data-([\w-]+)="([^"]*)"', m.group(1)))
        block = src[m.end():starts[i + 1].start() if i + 1 < len(starts) else len(src)]
        face = re.search(r'<span class="vocab-ar">(.*?)</span>', block, re.S)
        out.append((text(face.group(1)) if face else a.get('ar', ''), a.get('en', ''), a.get('translit', '')))
    return out


# Book 3 tables, recognised by their header row. Each maps the cells of a body
# row to (arabic, english) and gives the English word used in the sub-row label.
def _verbs(c):
    return ' · '.join(text(re.sub(r'<div\b.*?</div>', '', x, flags=re.S)) for x in c[:3]), text(c[3])


KINDS = [
    (('المَاضِي', 'المُضَارِع', 'المَصْدَر'), 'Verbs', _verbs),
    (('المُفْرَد', 'الجَمْع'), 'Plurals', lambda c: (text(c[0]) + ' · ج ' + text(c[1]), text(c[2]))),
    (('الكَلِمَة', 'ضِدُّهَا'), 'Opposites', lambda c: (text(c[0]) + ' ↔ ' + text(c[1]), text(c[2]))),
    (('الكَلِمَة', 'مُرَادِفُهَا'), 'Synonyms', lambda c: (text(c[0]) + ' = ' + text(c[1]), text(c[2]))),
    (('التَّعْبِير',), 'Expressions', lambda c: (text(c[0]), text(c[1]))),
    (('المَثَل',), 'Proverbs', lambda c: (text(c[0]), text(c[1]))),
    (('الكَلِمَة',), 'Vocabulary', lambda c: (text(c[0]), text(c[1]))),
]


def kind_of(head):
    for keys, label, fn in KINDS:
        if all(any(h.startswith(k) for h in head) for k in keys):
            return label, fn
    raise ValueError('unrecognised table header: %r' % (head,))


def book3_rows(src, f):
    rows, seen, n_items = [], set(), 0
    marks = [m.start() for m in re.finditer(r'<table\b', src)]
    assert marks, ('no tables', f)
    for i, pos in enumerate(marks):
        tbl = src[pos:src.index('</table>', pos)]
        heads = list(re.finditer(r'<span class="sh-ar">(.*?)</span>', src[:pos], re.S))
        trs = re.findall(r'<tr\b[^>]*>(.*?)</tr>', tbl, re.S)
        head = [text(c) for c in re.findall(r'<th\b[^>]*>(.*?)</th>', trs[0], re.S)]
        label, fn = kind_of(head)
        if i:  # the vocabulary table follows the unit row directly; later tables get a label
            rows.append(SUB.format(ar=text(heads[-1].group(1)) if heads else '', en=' · ' + label))
        for tr in trs[1:]:
            cells = re.findall(r'<td\b([^>]*)>(.*?)</td>', tr, re.S)
            if len(cells) == 1 and 'colspan' in cells[0][0]:      # a theme row inside the word table
                ar, _, en = text(cells[0][1]).partition(' · ')    # "عربي · English": only the Arabic in the Arabic face
                rows.append(SUB.format(ar=ar, en=(' · ' + en) if en else ''))
                continue
            ar, en = fn([c[1] for c in cells])
            assert ar and en, ('empty cell', f, tr[:120])
            rows.append(ROW.format(ar=ar, en=en))
            seen.add(bare(re.sub(r'<[^>]+>', ' ', ' '.join(c[1] for c in cells))))
            n_items += 1
    listed = ' | '.join(seen)
    extra = [(a, e) for a, e, _ in cards(src) if bare(a) not in listed]
    if extra:
        rows.append(SUB.format(ar='مِنَ البِطَاقَات', en=' · From the flashcards'))
        for a, e in extra:
            rows.append(ROW.format(ar=a, en=e))
            n_items += 1
    return rows, n_items


def build(book):
    rows, total = [], 0
    for n in BOOKS[book]:
        f = lesson_file(n)
        src = io.open(os.path.join(D, f), encoding='utf-8').read()
        ar, en = titles(src, f)
        rows.append(UNIT.format(n=n, ar=ar, en=en))
        if book == 3:
            r, k = book3_rows(src, f)
            rows += r
            total += k
        else:
            for a, e, t in cards(src):
                rows.append(ROW.format(ar=a, en=e + (TR.format(t=t) if t else '')))
                total += 1
    return '<tbody>\n' + '\n'.join(rows) + '\n' + IND + '</tbody>', total


def noun(book, n):
    return '%s words%s' % ('{:,}'.format(n), ' and expressions' if book == 3 else '')


def apply(book, write):
    path = os.path.join(D, 'vocab-print-book%d.html' % book)
    old = io.open(path, encoding='utf-8').read()
    body, total = build(book)
    new = re.sub(r'<tbody>.*?</tbody>', lambda m: body, old, count=1, flags=re.S)
    lessons = len(BOOKS[book])
    new, k = re.subn(r'(Printable Vocabulary List · )\d+ lessons · [\d,]+ words(?: and expressions)?',
                     r'\g<1>%d lessons · %s' % (lessons, noun(book, total)), new)
    assert k == 1, ('sheet count line', book, k)
    changed = new != old
    print('Book %d: %d lessons, %s -- %s' % (book, lessons, noun(book, total), 'CHANGED' if changed else 'unchanged'))
    if changed and write:
        io.open(path, 'w', encoding='utf-8', newline='').write(new)
    return lessons, total


def update_index(counts, write):
    path = os.path.join(D, 'vocab-print-index.html')
    old = io.open(path, encoding='utf-8').read()
    new = old
    for book, (lessons, total) in counts.items():
        pat = r'(vocab-print-book%d\.html.*?)\d+ lessons · [\d,]+ words(?: and expressions)?' % book
        new, k = re.subn(pat, r'\g<1>%d lessons · %s' % (lessons, noun(book, total)), new, count=1, flags=re.S)
        assert k == 1, ('index count', book)
    if new != old:
        print('vocab-print-index.html: counts CHANGED')
        if write:
            io.open(path, 'w', encoding='utf-8', newline='').write(new)


def selftest():
    # 1. Card reader: the vowelled face wins over a bare data-ar, translit is
    #    printed only when the card has one, and a title's &amp; is unescaped.
    #    (On 2026-12-13 this generator also rebuilt the committed Book 1 and 2
    #    sheets byte-for-byte -- 161 and 256 rows -- which is how the card
    #    format above was established.)
    seed = u'''<p class="lesson-title-ar">دَرْس</p><p class="lesson-title-en">Greetings &amp; Introductions</p>
<div class="vocab-card" data-ar="هذا" data-translit="hādhā" data-en="this">
  <span class="vocab-ar">هَذَا</span><span class="vocab-en">this</span></div>
<div class="vocab-card" data-ar="بَيْت" data-en="house"><span class="vocab-ar">بَيْت</span></div>'''
    got = [ROW.format(ar=a, en=e + (TR.format(t=t) if t else '')) for a, e, t in cards(seed)]
    assert got == [ROW.format(ar='هَذَا', en='this' + TR.format(t='hādhā')), ROW.format(ar='بَيْت', en='house')], got
    assert titles(seed, 'seed') == ('دَرْس', 'Greetings & Introductions')
    print('selftest: card reader takes the vowelled face and prints translit only where present')
    # 2. Book 3 reader: a seeded lesson with every table kind, a theme row, a
    #    root under the verb, and one card not in any table.
    seed = u'''<p class="lesson-title-ar">وَحْدَة</p><p class="lesson-title-en">Unit &amp; Test</p>
<table><tr><th>الكَلِمَة</th><th>English</th></tr>
<tr><td colspan="2">مَوْضُوع · Theme</td></tr>
<tr><td>بَيْت · ج بُيُوت</td><td>house</td></tr></table>
<div class="section-heading"><span class="sh-ar">الأَفْعَال</span><span class="sh-en">x</span></div>
<table><tr><th>المَاضِي</th><th>المُضَارِع</th><th>المَصْدَر</th><th>English</th></tr>
<tr><td>كَتَبَ<div>ك-ت-ب</div></td><td>يَكْتُبُ</td><td>كِتَابَة</td><td>to write</td></tr></table>
<div class="section-heading"><span class="sh-ar">الجُمُوع</span></div>
<table><tr><th>المُفْرَد</th><th>الجَمْع</th><th>English</th></tr><tr><td>قَلَم</td><td>أَقْلَام</td><td>pen</td></tr></table>
<div class="section-heading"><span class="sh-ar">الأَضْدَاد</span></div>
<table><tr><th>الكَلِمَة</th><th>ضِدُّهَا</th><th>English</th></tr><tr><td>كَبِير</td><td>صَغِير</td><td>big ↔ small</td></tr></table>
<div class="vocab-card" data-ar="كَتَبَ" data-en="wrote"></div>
<div class="vocab-card" data-ar="رَجَعَ إِلَى" data-en="returned to"></div>'''
    rows, k = book3_rows(seed, 'seed')
    flat = '\n'.join(rows)
    for want in ('مَوْضُوع</span> · Theme', 'بَيْت · ج بُيُوت', 'كَتَبَ · يَكْتُبُ · كِتَابَة', 'قَلَم · ج أَقْلَام',
                 'كَبِير ↔ صَغِير', 'رَجَعَ إِلَى', 'From the flashcards', '· Verbs', '· Plurals', '· Opposites'):
        assert want in flat, ('seed row missing', want)
    assert 'ك-ت-ب' not in flat, 'verb root leaked into the sheet'
    assert flat.count('كَتَبَ') == 1, 'card already listed in a table was printed twice'
    assert k == 5, ('seed item count', k)
    try:
        book3_rows(seed.replace('المُفْرَد', 'العَدَد').replace('الجَمْع', 'الرَّقَم'), 'seed')
    except ValueError:
        pass
    else:
        raise AssertionError('an unknown table header was read silently')
    print('selftest: Book 3 reader handles every table kind and refuses an unknown one')


if __name__ == '__main__':
    if '--selftest' in sys.argv:
        selftest()
        sys.exit()
    write = '--write' in sys.argv
    counts = {b: apply(b, write) for b in BOOKS}
    update_index(counts, write)
    if not write:
        print('(dry run -- pass --write to save)')
