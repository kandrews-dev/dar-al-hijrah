# -*- coding: utf-8 -*-
"""Site-wide mechanical audit: measure every page, never sample.

    python _siteaudit.py              report on the whole site
    python _siteaudit.py --json F     also write every finding to F as JSON

What it checks, per page, and why each one is here:

  dead-link     relative href/src whose target is not in `git ls-files`. Git,
                not the disk: the live site is built from what is TRACKED, and a
                file that exists only locally (git-ignored) is a 404 for everyone
                else.
  case-link     the target exists only under different capitalisation. Windows
                forgives that; GitHub Pages runs on Linux and returns 404.
  root-link     href="/..." -- on a GitHub Pages *project* site "/" is the
                domain root, not the repo, so these break there.
  bad-fragment  page.html#x where page.html has no id/name "x".
  structure     tag balance with a real stack (regex tag counting has produced
                phantom faults here before).
  nested-a      an <a> inside an <a>: the parser closes the outer one early, so
                the markup the author wrote is not the markup the browser builds.
  dup-id        one id used twice on a page (fragment links and getElementById
                then hit the first one only).
  handler-syntax  every on*="" handler and javascript: URL is compiled by node.
                A syntax error there means the control silently does nothing.
  undefined-fn  a handler calls a function defined neither in js/main.js nor in
                the page's own <script>.
  script-syntax every inline <script> compiled by node.
  head          <html lang>, charset, viewport, non-empty <title>, description.
  img-alt       <img> with no alt attribute at all (alt="" is a valid choice).
  empty-link    <a href> with no text, no labelled image and no aria-label.
  quiz          .mcq-question without data-correct, .tf-question without
                data-answer, T/F questions without exactly two buttons.
  css-var       var(--x) with no fallback where --x is defined nowhere.
  mojibake      UTF-8 read as Latin-1 (Ã©, â€, Ø§ ...) or U+FFFD.
  year-attr     data-min-year / data-max-year outside 1-5.
  dictionary    the graded dictionary (pages/arabic/dictionary-*.html) read as
                one book, in the letter order of its index: every part links
                the part before and after it; every count it states -- a page's
                "N words", a teaser's "N more words", a letter's "N words in K
                parts", the index tiles and grand total -- equals the entries
                actually on the pages; and no build-log narration ("skipped",
                "verified", "batch", "Coming next" ...) is left in its prose
                or its meta descriptions. All three have been wrong here at
                once (2026-12-13). It also refuses any credit of the glossary
                to the University of Madinah: the book is Imam Muhammad ibn
                Saud Islamic University's (title page, 1421/2000), and 137
                pages said otherwise until 2026-12-14.

Site-wide: duplicate lesson ids (markLessonComplete) and quiz ids across pages
(progress and scores are stored by id, so a collision merges two records),
duplicate <title>s, pages no other page links to, and .html paths hard-coded in
js/main.js that do not exist.

The self-test runs first: a synthetic page carrying one of each defect must be
flagged for every one of them, and a clean page for none. If it fails, the TOOL
is wrong, not the site -- fix it before believing a single number.
"""
import io, os, re, sys, json, subprocess, tempfile, posixpath
from html.parser import HTMLParser
from urllib.parse import urlsplit, unquote

sys.stdout.reconfigure(encoding='utf-8')
BASE = os.path.dirname(os.path.abspath(__file__))

VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
        'meta', 'param', 'source', 'track', 'wbr'}
# Elements whose end tag the HTML parser may legally infer.
OPTIONAL_END = {'p', 'li', 'dt', 'dd', 'option', 'tr', 'td', 'th', 'thead',
                'tbody', 'tfoot', 'colgroup', 'rt', 'rp', 'optgroup'}


# ─────────────────────────────────────────────────────────────── parsing
class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.faults = [], []
        self.ids, self.names = {}, set()
        self.links, self.handlers, self.scripts = [], [], []
        self.styles, self.inline_styles = [], []
        self.a_stack, self.nested, self.empty_a = [], [], []
        self.imgs_noalt, self.year_attrs = [], []
        self.title, self._in_title = None, False
        self.meta, self.html_lang, self.charset = {}, None, False
        self._script, self._style = None, None
        self.mcq_nocorrect = self.tf_noanswer = 0
        self.tf_questions, self.tf_buttons = 0, 0
        self.quiz_ids, self.lesson_ids = [], []

    def handle_starttag(self, tag, attrs):
        line = self.getpos()[0]
        a = {k: (v if v is not None else '') for k, v in attrs}
        if tag == 'html':
            self.html_lang = a.get('lang')
        if a.get('id'):
            self.ids[a['id']] = self.ids.get(a['id'], 0) + 1
        if tag == 'a' and a.get('name'):
            self.names.add(a['name'])
        for k in ('href', 'src'):
            if k in a and tag not in ('base',):
                v = a[k].strip()
                if v.lower().startswith('javascript:'):
                    self.handlers.append((k, unquote(v[11:]), line))
                else:
                    self.links.append((tag, k, v, line))
        for k, v in attrs:
            if k.startswith('on') and v:
                self.handlers.append((k, v, line))
                self.lesson_ids += re.findall(r"markLessonComplete\(\s*'([^']+)'", v)
        if a.get('style'):
            self.inline_styles.append(a['style'])
        for k in ('data-min-year', 'data-max-year'):
            if k in a:
                self.year_attrs.append((k, a[k], line))
        cls = ' %s ' % a.get('class', '')
        if ' mcq-question ' in cls and 'data-correct' not in a:
            self.mcq_nocorrect += 1
        if ' tf-question ' in cls:
            self.tf_questions += 1
            if 'data-answer' not in a:
                self.tf_noanswer += 1
        if ' tf-btn ' in cls and 'data-val' in a:
            self.tf_buttons += 1
        if a.get('data-quiz-id'):
            self.quiz_ids.append(a['data-quiz-id'])
        if tag == 'a':
            if self.a_stack:
                self.nested.append(line)
            label = a.get('aria-label', '').strip() or a.get('title', '').strip()
            self.a_stack.append({'line': line, 'text': '', 'label': label,
                                 'href': 'href' in a})
        if tag == 'img':
            if 'alt' not in a:
                self.imgs_noalt.append(line)
            elif a['alt'].strip():
                for an in self.a_stack:
                    an['label'] = an['label'] or a['alt']
        if tag == 'title':
            self._in_title, self.title = True, ''
        if tag == 'meta':
            if 'charset' in a or a.get('http-equiv', '').lower() == 'content-type':
                self.charset = True
            if a.get('name'):
                self.meta[a['name'].lower()] = a.get('content', '')
        if tag == 'script':
            self._script = {'type': a.get('type', '').lower(), 'src': a.get('src'),
                            'line': line, 'code': ''}
        if tag == 'style':
            self._style = ''
        if tag not in VOID:
            self.stack.append((tag, line))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.stack and self.stack[-1][0] == tag:
            self.stack.pop()

    def handle_endtag(self, tag):
        line = self.getpos()[0]
        if tag == 'title':
            self._in_title = False
        if tag == 'script' and self._script is not None:
            self.scripts.append(self._script)
            self._script = None
        if tag == 'style' and self._style is not None:
            self.styles.append(self._style)
            self._style = None
        if tag == 'a' and self.a_stack:
            an = self.a_stack.pop()
            if an['href'] and not an['text'].strip() and not an['label']:
                self.empty_a.append(an['line'])
            if self.a_stack:  # inner text also labels the outer anchor
                self.a_stack[-1]['text'] += an['text']
        if tag in VOID:
            return
        # pop through elements whose end tag may be implied
        while self.stack and self.stack[-1][0] != tag and \
                self.stack[-1][0] in OPTIONAL_END and \
                any(t == tag for t, _ in self.stack):
            self.stack.pop()
        if not self.stack:
            self.faults.append(('</%s> with nothing open' % tag, line))
        elif self.stack[-1][0] != tag:
            self.faults.append(('</%s> closes <%s> opened at line %d'
                                % (tag, self.stack[-1][0], self.stack[-1][1]), line))
            if any(t == tag for t, _ in self.stack):
                while self.stack and self.stack[-1][0] != tag:
                    self.stack.pop()
                self.stack.pop()
        else:
            self.stack.pop()

    def handle_data(self, data):
        if self._script is not None:
            self._script['code'] += data
        elif self._style is not None:
            self._style += data
        if self._in_title:
            self.title += data
        if self.a_stack:
            self.a_stack[-1]['text'] += data


def parse(html):
    p = Page()
    p.feed(html)
    p.close()
    return p


# ─────────────────────────────────────────────────────── link resolution
def resolve(page, url):
    """-> (kind, target, fragment). kind: ext | same | rel | root"""
    parts = urlsplit(url)
    if parts.scheme or url.startswith('//'):
        return ('ext', None, None)
    path, frag = unquote(parts.path), unquote(parts.fragment)
    if not path:
        return ('same', page, frag)
    if path.startswith('/'):
        return ('root', path, frag)
    tgt = posixpath.normpath(posixpath.join(posixpath.dirname(page), path))
    return ('rel', tgt, frag)


# ──────────────────────────────────────────────────── JS: compile + calls
NODE_JS = r"""
const fs = require('fs'), vm = require('vm');
const items = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const out = items.map(([kind, code]) => {
  try {
    if (kind === 'script') new vm.Script(code);
    else new Function('event', code);
    return null;
  } catch (e) { return String(e.message); }
});
fs.writeFileSync(process.argv[3], JSON.stringify(out));
"""


def node_compile(items):
    """items: list of (kind, code) -> list of error-or-None, via one node run."""
    if not items:
        return []
    d = tempfile.mkdtemp(prefix='siteaudit-')
    js, src, dst = (os.path.join(d, n) for n in ('c.js', 'in.json', 'out.json'))
    io.open(js, 'w', encoding='utf-8').write(NODE_JS)
    io.open(src, 'w', encoding='utf-8').write(json.dumps(items))
    r = subprocess.run(['node', js, src, dst], capture_output=True)
    if r.returncode:
        sys.exit('node failed: ' + r.stderr.decode('utf-8', 'replace'))
    return json.load(io.open(dst, encoding='utf-8'))


STRINGS = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`")
CALL = re.compile(r'(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(')
KEYWORDS = {'if', 'for', 'while', 'switch', 'catch', 'function', 'return',
            'typeof', 'new', 'void', 'delete', 'await', 'with', 'in', 'of'}
BUILTINS = {'alert', 'confirm', 'prompt', 'setTimeout', 'setInterval',
            'clearTimeout', 'clearInterval', 'parseInt', 'parseFloat', 'Number',
            'String', 'Boolean', 'Array', 'Object', 'encodeURIComponent',
            'decodeURIComponent', 'encodeURI', 'decodeURI', 'print', 'open',
            'close', 'scrollTo', 'scrollBy', 'scroll', 'fetch', 'isNaN',
            'requestAnimationFrame', 'isFinite', 'Date', 'RegExp',
            'getComputedStyle', 'matchMedia', 'structuredClone', 'focus', 'blur'}
DEFS = [re.compile(r'function\s*\*?\s*([A-Za-z_$][\w$]*)'),
        re.compile(r'window\.([A-Za-z_$][\w$]*)\s*='),
        re.compile(r'(?:var|let|const)\s+([A-Za-z_$][\w$]*)\s*=')]


def defined_names(code):
    out = set()
    for rx in DEFS:
        out.update(rx.findall(code))
    return out


def called_names(code):
    return {n for n in CALL.findall(STRINGS.sub("''", code))
            if n not in KEYWORDS and n not in BUILTINS}


# ─────────────────────────────────────────────────────────────── CSS vars
VAR_DEF = re.compile(r'(--[A-Za-z0-9_-]+)\s*:')
VAR_USE = re.compile(r'var\(\s*(--[A-Za-z0-9_-]+)\s*([,)])')
JS_VAR_DEF = re.compile(r"setProperty\(\s*['\"](--[A-Za-z0-9_-]+)")

MOJIBAKE = re.compile('[ÃÂØÙ][\u0080-\u00bf]|â€|\ufffd')


# ──────────────────────────────────────────────────────────────── audit
def audit(pages, tracked, mainjs, maincss):
    """pages: {relpath: html}. Returns (findings, sitewide)."""
    F = []

    def add(page, check, detail, line=0):
        F.append({'check': check, 'page': page, 'line': line, 'detail': detail})

    parsed = {rel: parse(h) for rel, h in pages.items()}
    anchors = {rel: set(p.ids) | p.names for rel, p in parsed.items()}
    lower = {t.lower(): t for t in tracked}
    dirs = set()
    for t in tracked:
        d = posixpath.dirname(t)
        while d:
            dirs.add(d)
            d = posixpath.dirname(d)

    js_defs = defined_names(mainjs)
    css_defs = set(VAR_DEF.findall(maincss)) | set(JS_VAR_DEF.findall(mainjs))
    inbound = {rel: set() for rel in pages}
    lesson_ids, quiz_ids, titles = {}, {}, {}
    compile_items, compile_where = [], []

    for rel, p in sorted(parsed.items()):
        for msg, line in p.faults:
            add(rel, 'structure', msg, line)
        for tag, line in p.stack:
            if tag not in ('html', 'body', 'head') and tag not in OPTIONAL_END:
                add(rel, 'structure', 'unclosed <%s>' % tag, line)
        for line in p.nested:
            add(rel, 'nested-a', '<a> opened inside another <a>', line)
        for i, c in sorted(p.ids.items()):
            if c > 1:
                add(rel, 'dup-id', 'id="%s" x%d' % (i, c))

        # ── links
        for tag, attr, url, line in p.links:
            if not url:
                if attr == 'src':
                    add(rel, 'dead-link', 'empty src on <%s>' % tag, line)
                continue
            kind, tgt, frag = resolve(rel, url)
            if kind == 'ext':
                continue
            if kind == 'root':
                add(rel, 'root-link', url, line)
                continue
            if kind == 'rel':
                if tgt.startswith('..'):
                    add(rel, 'dead-link', '%s (leaves the site)' % url, line)
                    continue
                if tgt in dirs or tgt == '.' or url.endswith('/'):
                    tgt = posixpath.normpath(posixpath.join(tgt, 'index.html'))
                if tgt not in tracked:
                    if tgt.lower() in lower:
                        add(rel, 'case-link', '%s -> real file is %s'
                            % (url, lower[tgt.lower()]), line)
                    elif os.path.exists(os.path.join(BASE, tgt)):
                        add(rel, 'dead-link', '%s (exists locally, NOT tracked'
                            ' -- 404 on the live site)' % url, line)
                    else:
                        add(rel, 'dead-link', url, line)
                    continue
                if tgt in inbound and tgt != rel:
                    inbound[tgt].add(rel)
            if frag and frag.lower() != 'top' and tgt in anchors and \
                    frag not in anchors[tgt]:
                add(rel, 'bad-fragment', url, line)

        # ── handlers and scripts
        page_defs = set(js_defs)
        for s in p.scripts:
            page_defs |= defined_names(s['code'])
        for attr, code, line in p.handlers:
            compile_items.append(('handler', code))
            compile_where.append((rel, line, attr, code))
            for n in sorted(called_names(code) - page_defs):
                add(rel, 'undefined-fn', '%s() in %s' % (n, attr), line)
        for s in p.scripts:
            if s['src']:
                continue
            if s['type'] in ('', 'text/javascript', 'application/javascript'):
                compile_items.append(('script', s['code']))
                compile_where.append((rel, s['line'], 'script', s['code'][:60]))
            elif 'json' in s['type']:
                try:
                    json.loads(s['code'])
                except ValueError as e:
                    add(rel, 'script-syntax', 'JSON: %s' % e, s['line'])

        # ── head
        if not p.html_lang:
            add(rel, 'head', 'no <html lang>')
        if not p.charset:
            add(rel, 'head', 'no <meta charset>')
        if 'viewport' not in p.meta:
            add(rel, 'head', 'no viewport meta')
        if not (p.title or '').strip():
            add(rel, 'head', 'empty or missing <title>')
        else:
            titles.setdefault(p.title.strip(), []).append(rel)
        if not p.meta.get('description', '').strip():
            add(rel, 'head', 'no meta description')

        # ── a11y
        for line in p.imgs_noalt:
            add(rel, 'img-alt', '<img> without alt', line)
        for line in p.empty_a:
            add(rel, 'empty-link', '<a> with no text or label', line)

        # ── quiz contracts and ids
        if p.mcq_nocorrect:
            add(rel, 'quiz', '%d .mcq-question without data-correct' % p.mcq_nocorrect)
        if p.tf_noanswer:
            add(rel, 'quiz', '%d .tf-question without data-answer' % p.tf_noanswer)
        if p.tf_questions and p.tf_buttons != 2 * p.tf_questions:
            add(rel, 'quiz', 'T/F: %d buttons for %d questions'
                % (p.tf_buttons, p.tf_questions))
        seen = {}
        for q in p.quiz_ids:
            seen[q] = seen.get(q, 0) + 1
            quiz_ids.setdefault(q, set()).add(rel)
        for q, c in seen.items():
            if c > 1:
                add(rel, 'quiz', 'data-quiz-id="%s" used %d times on the page' % (q, c))
        for lid in set(p.lesson_ids):
            lesson_ids.setdefault(lid, set()).add(rel)
        for k, v, line in p.year_attrs:
            if v not in ('1', '2', '3', '4', '5'):
                add(rel, 'year-attr', '%s="%s"' % (k, v), line)

        # ── css vars
        local = set(css_defs)
        for blob in p.styles + p.inline_styles:
            local |= set(VAR_DEF.findall(blob))
        for s in p.scripts:
            local |= set(JS_VAR_DEF.findall(s['code']))
        missing = {}
        for blob in p.styles + p.inline_styles:
            for name, nxt in VAR_USE.findall(blob):
                if nxt == ')' and name not in local:
                    missing[name] = missing.get(name, 0) + 1
        for name, c in sorted(missing.items()):
            add(rel, 'css-var', 'var(%s) x%d, never defined' % (name, c))

        # ── text
        m = MOJIBAKE.findall(pages[rel])
        if m:
            add(rel, 'mojibake', '%d sequence(s), e.g. %r' % (len(m), m[0]))

    # ── compile every handler and inline script with node, in one run
    for (rel, line, attr, code), err in zip(compile_where, node_compile(compile_items)):
        if err:
            chk = 'script-syntax' if attr == 'script' else 'handler-syntax'
            add(rel, chk, '%s: %s -- %s' % (attr, err, code[:90].replace('\n', ' ')), line)

    # ── main.css itself
    for name, nxt in VAR_USE.findall(maincss):
        if nxt == ')' and name not in css_defs:
            add('css/main.css', 'css-var', 'var(%s) never defined' % name)

    for pg, detail in dictionary_checks(pages):
        add(pg, 'dictionary', detail)

    site = {
        'lesson-id collisions': {k: sorted(v) for k, v in lesson_ids.items() if len(v) > 1},
        'quiz-id collisions': {k: sorted(v) for k, v in quiz_ids.items() if len(v) > 1},
        'duplicate titles': {k: v for k, v in titles.items() if len(v) > 1},
        'orphans': sorted(r for r, srcs in inbound.items()
                          if not srcs and r != 'index.html'),
        'main.js dead paths': sorted(
            u for u in set(re.findall(r"['\"]((?:\.\./)*(?:pages/)?[\w./-]+\.html)", mainjs))
            if not any(t.endswith(u.lstrip('./').split('../')[-1]) for t in tracked)),
    }
    return F, site


# ─────────────────────────────────────────────────────────── dictionary
DICT_DIR = 'pages/arabic/'
DICT_PAGE = re.compile(r'dictionary-([a-z]+)(?:-(\d+))?\.html$')
DICT_BUILDLOG = re.compile(
    r'skipped|duplicate|de-dup|verified|genuine|\bbatch|now built|now complete|This completes|'
    r'built so far|letter-divider|-word close|Coming next|مكتمل|Next batch|in progress|'
    r'Not yet built|never reconstructed|working as intended')
# The glossary is Imam Muhammad ibn Saud Islamic University's (its title and
# cataloguing pages, 1421/2000). The site credited Madinah from August to
# December 2026; any page that names Madinah as the source is wrong.
DICT_SOURCE_MSG = ('names the University of Madinah: the glossary is Imam Muhammad ibn Saud '
                   'Islamic University\'s (Riyadh, 1421/2000), per its title page')


def meta_desc(s):
    """Text of every description meta tag (name= or property=, either order)."""
    head = s[:s.find('</head>')] if '</head>' in s else ''
    out = []
    for tag in re.findall(r'<meta\b[^>]*>', head):
        if re.search(r'(?:name|property)="(?:og:|twitter:)?description"', tag):
            m = re.search(r'content="([^"]*)"', tag)
            if m:
                out.append(m.group(1))
    return ' '.join(out)


def dictionary_checks(pages):
    """(page, detail) for every break in the dictionary's chain, every stated
    count that disagrees with the entries on the pages, any build-log prose
    (in the page or its meta description), and any credit of the glossary to
    the University of Madinah."""
    index = pages.get(DICT_DIR + 'dictionary-index.html')
    if index is None:
        return []
    out = []
    letters = []
    for L in re.findall(r'href="dictionary-([a-z]+)\.html"', index):
        if L != 'index' and L not in letters:
            letters.append(L)
    parts = {}
    for rel in pages:
        m = DICT_PAGE.search(rel)
        if rel.startswith(DICT_DIR) and m and m.group(1) != 'index':
            parts.setdefault(m.group(1), []).append((int(m.group(2) or 1), rel))
    for L in sorted(set(parts) - set(letters)):
        out.append((parts[L][0][1], 'letter "%s" has pages but no tile on the index' % L))
    chain, letter_of = [], {}
    for L in letters:
        ps = [r for _, r in sorted(parts.get(L, []))]
        if not ps:
            out.append((DICT_DIR + 'dictionary-index.html', 'tile for "%s" but no pages' % L))
        for r in ps:
            letter_of[r] = L
        chain += ps
    entries = {r: pages[r].count('class="dict-entry"') for r in chain}
    total = {L: sum(entries[r] for r in chain if letter_of[r] == L) for L in letters}
    nparts = {L: sum(1 for r in chain if letter_of[r] == L) for L in letters}
    name = lambda r: r.rsplit('/', 1)[-1]

    for i, r in enumerate(chain):
        s = pages[r]
        L = letter_of[r]
        main = s[s.find('<main'):s.find('</main>')]
        navs = re.findall(r'<div style="margin-top:var\(--space-lg\);display:flex;justify-content:space-between[^"]*">(.*?)</div>', main, re.S)
        hrefs = re.findall(r'href="([^"]+)"', navs[-1]) if navs else []
        if i > 0 and name(chain[i - 1]) not in hrefs:
            out.append((r, 'bottom nav does not link the previous part %s' % name(chain[i - 1])))
        if i + 1 < len(chain) and name(chain[i + 1]) not in hrefs:
            out.append((r, 'bottom nav does not link the next part %s' % name(chain[i + 1])))
        m = re.search(r'<strong>(\d+) (?:more )?words?</strong>', main)
        if not m:
            out.append((r, 'no "<strong>N words</strong>" count in the intro'))
        elif int(m.group(1)) != entries[r]:
            out.append((r, 'intro says %s words; the page has %d entries' % (m.group(1), entries[r])))
        same = [x for x in chain if letter_of[x] == L]
        nxt = same[same.index(r) + 1] if same.index(r) + 1 < len(same) else None
        prose = re.sub(r'<p class="dict-(?:gloss|def-ar)">.*?</p>', '', main, flags=re.S)
        prose = re.sub(r'<strong>\d+ (?:more )?words?</strong>', '', prose, count=1)  # the page's own count
        prose = re.sub(r'<[^>]+>', '', prose)
        for n in re.findall(r'(\d+) more words?\b', prose):
            if nxt is None or int(n) != entries[nxt]:
                out.append((r, '"%s more words" but %s has %s' % (
                    n, name(nxt) if nxt else 'no next part', entries[nxt] if nxt else '-')))
        for n, k in re.findall(r'(\d+) words in (\d+) parts', prose):
            if (int(n), int(k)) != (total[L], nparts[L]):
                out.append((r, 'says %s words in %s parts; the letter has %d in %d' % (n, k, total[L], nparts[L])))
        for n in re.findall(r'runs to (\d+) words', prose):
            if int(n) != total[L]:
                out.append((r, 'says the letter runs to %s words; it has %d' % (n, total[L])))
        for w in sorted(set(DICT_BUILDLOG.findall(prose))):
            out.append((r, 'build-log wording: "%s"' % w))
        for w in sorted(set(DICT_BUILDLOG.findall(meta_desc(s)))):
            out.append((r, 'build-log wording in the meta description: "%s"' % w))
        if 'University of Madinah' in s:
            out.append((r, DICT_SOURCE_MSG))

    idx = DICT_DIR + 'dictionary-index.html'
    for L, n in re.findall(r'href="dictionary-([a-z]+)\.html".*?(\d[\d,]*) words</span>', index, re.S):
        if L in total and int(n.replace(',', '')) != total[L]:
            out.append((idx, 'tile "%s" says %s words; the letter has %d' % (L, n, total[L])))
    m = re.search(r'(\d[\d,]*) words, from ', index)
    if m and int(m.group(1).replace(',', '')) != sum(total.values()):
        out.append((idx, 'grand total says %s; the pages hold %d' % (m.group(1), sum(total.values()))))
    for w in sorted(set(DICT_BUILDLOG.findall(re.sub(r'<[^>]+>', '', index)))):
        out.append((idx, 'build-log wording: "%s"' % w))
    for w in sorted(set(DICT_BUILDLOG.findall(meta_desc(index)))):
        out.append((idx, 'build-log wording in the meta description: "%s"' % w))
    if 'University of Madinah' in index:
        out.append((idx, DICT_SOURCE_MSG))
    return out


def dict_selftest():
    D = DICT_DIR
    nav = lambda *h: ('<div style="margin-top:var(--space-lg);display:flex;justify-content:space-between">'
                      + ''.join('<a href="%s">x</a>' % x for x in h) + '</div>')
    entry = '<div class="dict-entry"><p class="dict-gloss">g</p></div>'
    page = lambda intro, box, n, *h: '<main><p><strong>%d words</strong> %s</p>%s<p>%s</p>%s</main>' % (
        intro, '', entry * n, box, nav(*h))
    good = {
        D + 'dictionary-index.html': '<a href="dictionary-aa.html"><span>2 words</span></a>'
                                     '<a href="dictionary-bb.html"><span>1 words</span></a><p>3 words, from x</p>',
        D + 'dictionary-aa.html': page(1, 'continues in Part 2 — 1 more word.', 1, 'dictionary-aa-2.html'),
        D + 'dictionary-aa-2.html': page(1, 'aa — 2 words in 2 parts.', 1, 'dictionary-aa.html', 'dictionary-bb.html'),
        D + 'dictionary-bb.html': page(1, '', 1, 'dictionary-aa-2.html'),
    }
    # an intro may word its own count "N more words"; that is not a teaser for the next part
    good[D + 'dictionary-aa-2.html'] = good[D + 'dictionary-aa-2.html'].replace('<strong>1 words', '<strong>1 more words')
    if dictionary_checks(good):
        sys.exit('SELF-TEST FAILED: clean dictionary flagged: %s' % dictionary_checks(good))
    faults = [
        ('dictionary-aa.html', '1 more word', '5 more words', 'more words'),
        ('dictionary-aa-2.html', '2 words in 2 parts', '9 words in 2 parts', 'parts'),
        ('dictionary-aa-2.html', '<a href="dictionary-bb.html">', '<a href="dictionary-index.html">', 'next part'),
        ('dictionary-bb.html', '<strong>1 words', '<strong>4 words', 'intro says'),
        ('dictionary-bb.html', '</main>', 'One duplicate skipped.</main>', 'build-log'),
        ('dictionary-bb.html', '<main>', '<head><meta content="Ten words, verified." '
                                         'name="description"></head><main>', 'meta description'),
        ('dictionary-aa.html', '</main>', 'From the Islamic University of Madinah glossary.</main>', 'Madinah'),
        ('dictionary-index.html', '<a href', '<head><meta property="og:description" content='
                                            '"from the University of Madinah"></head><a href', 'Madinah'),
        ('dictionary-index.html', '<span>1 words', '<span>7 words', 'tile'),
        ('dictionary-index.html', '3 words, from', '30 words, from', 'grand total'),
    ]
    for f, old, new, expect in faults:
        bad = dict(good)
        bad[D + f] = bad[D + f].replace(old, new, 1)
        got = dictionary_checks(bad)
        if not any(expect in d for _, d in got):
            sys.exit('SELF-TEST FAILED: dictionary check missed a seeded "%s" fault' % expect)


# ──────────────────────────────────────────────────────────── self-test
GOOD_HEAD = ('<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">'
             '<meta name="viewport" content="w"><title>%s</title>'
             '<meta name="description" content="d"></head><body><main>')


def selftest():
    pages = {
        'index.html': GOOD_HEAD % 'Home' + '<a href="pages/a.html">a</a>'
                      '<a href="pages/bad.html#sec">b</a></main></body></html>',
        'pages/a.html': GOOD_HEAD % 'A' + '<h2 id="sec">S</h2>'
                        '<a href="../index.html#top">home</a>'
                        '<button onclick="markLessonComplete(\'t-a\');this.closest(\'div\')">'
                        'ok</button><img src="../x.png" alt=""><p>one<p>two'
                        '<div style="color:var(--ink)">x</div>'
                        '<div style="color:var(--nope, red)">x</div>'
                        '</main></body></html>',
        'pages/bad.html': '<!DOCTYPE html><html><head><title></title></head><body>'
                          '<h2 id="sec">S</h2>'
                          '<a href="missing.html">dead</a>'
                          '<a href="A.html">case</a>'
                          '<a href="a.html#nope">frag</a>'
                          '<a href="/pages/a.html">root</a>'
                          '<a href="a.html">out<a href="a.html">in</a></a>'
                          '<i id="d"></i><i id="d"></i>'
                          '<button onclick="go(\\\'x\\\')">syntax</button>'
                          '<button onclick="notDefined()">undef</button>'
                          '<img src="../x.png"><a href="a.html"></a>'
                          '<div style="color:var(--nope)">v</div>'
                          '<p>caf\u00c3\u00a9</p><span data-min-year="9">y</span>'
                          '<div class="mcq-question">q</div>'
                          '<script>var x = ;</script>'
                          '<section><div></section></body></html>',
    }
    tracked = {'index.html', 'pages/a.html', 'pages/bad.html', 'x.png'}
    mainjs = 'function markLessonComplete(id){}'
    maincss = ':root{--ink:#000}'
    F, site = audit(pages, tracked, mainjs, maincss)
    got = {f['check'] for f in F if f['page'] == 'pages/bad.html'}
    want = {'dead-link', 'case-link', 'bad-fragment', 'root-link', 'nested-a',
            'dup-id', 'handler-syntax', 'undefined-fn', 'img-alt', 'empty-link',
            'css-var', 'mojibake', 'year-attr', 'quiz', 'script-syntax',
            'structure', 'head'}
    clean = [f for f in F if f['page'] != 'pages/bad.html']
    if want - got:
        sys.exit('SELF-TEST FAILED: missed %s' % sorted(want - got))
    if clean:
        sys.exit('SELF-TEST FAILED: false positives on clean pages: %s' % clean)
    # no lang, no charset, no viewport, empty title, no description
    if len([f for f in F if f['check'] == 'head']) != 5:
        sys.exit('SELF-TEST FAILED: expected 5 head faults on the bad page')
    dict_selftest()


# ─────────────────────────────────────────────────────────────── main
def main():
    selftest()
    print('self-test: every seeded defect caught, clean pages clean — tool trusted\n')
    out = subprocess.run(['git', 'ls-files', '-z'], cwd=BASE,
                         capture_output=True).stdout.decode('utf-8')
    tracked = {p for p in out.split('\0') if p}
    rels = sorted(p for p in tracked if p.endswith('.html'))
    pages = {r: io.open(os.path.join(BASE, r), encoding='utf-8').read() for r in rels}
    mainjs = io.open(os.path.join(BASE, 'js', 'main.js'), encoding='utf-8').read()
    maincss = io.open(os.path.join(BASE, 'css', 'main.css'), encoding='utf-8').read()
    F, site = audit(pages, tracked, mainjs, maincss)

    by = {}
    for f in F:
        by.setdefault(f['check'], []).append(f)
    print('=== %d pages audited ===' % len(pages))
    for chk in sorted(by, key=lambda c: -len(by[c])):
        print('  %-15s %5d finding(s) on %d page(s)'
              % (chk, len(by[chk]), len({f['page'] for f in by[chk]})))
    for chk in sorted(by):
        print('\n--- %s ---' % chk)
        for f in by[chk][:25]:
            print('  %s:%s  %s' % (f['page'], f['line'], f['detail']))
        if len(by[chk]) > 25:
            print('  ... %d more' % (len(by[chk]) - 25))
    print()
    for k, v in site.items():
        print('--- %s: %d' % (k, len(v)))
        items = list(v.items()) if isinstance(v, dict) else v
        for it in items[:20]:
            print('  ', it)
    if '--json' in sys.argv:
        dst = sys.argv[sys.argv.index('--json') + 1]
        io.open(dst, 'w', encoding='utf-8').write(
            json.dumps({'findings': F, 'site': site}, ensure_ascii=False, indent=1))
    return 1 if F else 0


if __name__ == '__main__':
    sys.exit(main())
