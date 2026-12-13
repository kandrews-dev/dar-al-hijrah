# -*- coding: utf-8 -*-
"""Remove the "AI quiz" block from every lesson page.

    python _rm_aiquiz.py          dry run: show what would be cut, per page
    python _rm_aiquiz.py --write  cut it

Why it goes. The block ("اخْتِبَارٌ جَدِيدٌ بِالذَّكَاءِ الاصْطِنَاعِي" / "AI-Generated
Practice Quiz", a ✨ Generate button) worked on none of the 97 pages that had it:
  - 58 called generateAIQuiz('id') with one argument; the function needs three
    and returned at once on the missing target -- the click did nothing;
  - 2 had a backslash outside a string in the handler -- a SyntaxError, so the
    button could not even compile;
  - the rest POSTed to api.anthropic.com from the browser with no API key and
    no CORS permission, and printed "Could not generate quiz. Check your
    connection." A static site cannot hold a key without publishing it.
It is also the most "AI-generated" thing on the site, which the owner has asked
to be removed wherever it shows (see the no-brochure-copy directive).

How the cut is chosen. The page is parsed into an element tree with source
offsets. From the AI button we climb while the ancestor still holds nothing but
the AI block -- no other button, link, form field or quiz, and no text beyond
the block's own short blurb -- and cut the highest such ancestor, plus a
preceding <!-- AI quiz --> comment and a section heading that sits immediately
before it and names the AI quiz. A page whose block does not fit that shape is
reported and left alone. Every cut is a whole element, so tag balance holds;
_siteaudit.py re-checks structure afterwards.
"""
import io, re, sys, subprocess
from html.parser import HTMLParser

sys.stdout.reconfigure(encoding='utf-8')
WRITE = '--write' in sys.argv
VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
        'meta', 'param', 'source', 'track', 'wbr'}
OPTIONAL_END = {'p', 'li', 'dt', 'dd', 'option', 'tr', 'td', 'th'}
AI_WORDS = re.compile(r'generat|quiz|practice|question|AI|الذَّكَاء|الذكاء|اخْتِبَار|اختبار|'
                      r'جَدِيد|جديد|أنشئ|fresh|every quiz|real time|different', re.I)


class Tree(HTMLParser):
    def __init__(self, src):
        super().__init__(convert_charrefs=True)
        self.src = src
        self.line_at = [0] + [m.end() for m in re.finditer('\n', src)]
        self.root = {'tag': '#root', 'attrs': {}, 'start': 0, 'end': len(src),
                     'children': [], 'parent': None, 'text': ''}
        self.stack = [self.root]

    def off(self):
        line, col = self.getpos()
        return self.line_at[line - 1] + col

    def handle_starttag(self, tag, attrs):
        start = self.off()
        node = {'tag': tag, 'attrs': {k: v or '' for k, v in attrs}, 'start': start,
                'end': start + len(self.get_starttag_text()), 'children': [],
                'parent': self.stack[-1], 'text': ''}
        self.stack[-1]['children'].append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        start = self.off()
        end = self.src.index('>', start) + 1
        while len(self.stack) > 1 and self.stack[-1]['tag'] != tag and \
                self.stack[-1]['tag'] in OPTIONAL_END:
            self.stack.pop()['end'] = start
        if len(self.stack) > 1 and self.stack[-1]['tag'] == tag:
            self.stack.pop()['end'] = end

    def handle_data(self, data):
        for n in self.stack:
            n['text'] += data


def walk(n):
    yield n
    for c in n['children']:
        yield from walk(c)


def foreign(node, button):
    """True if `node` holds anything that is not part of the AI block."""
    for d in walk(node):
        if d is button:
            continue
        if d['tag'] in ('a', 'input', 'select', 'textarea', 'details', 'table', 'ul', 'ol') \
                or (d['tag'] == 'button' and d is not button) \
                or 'data-quiz' in d['attrs'] or 'data-correct' in d['attrs']:
            return True
    text = node['text'].replace(button['text'], ' ')
    text = ' '.join(text.split())
    if len(text) > 260:
        return True
    # what is left must read as the AI blurb, not lesson content
    return bool(text) and not AI_WORDS.search(text)


def plan(src):
    t = Tree(src)
    t.feed(src)
    t.close()
    cuts = []
    for b in walk(t.root):
        if b['tag'] != 'button' or 'generateAIQuiz' not in b['attrs'].get('onclick', ''):
            continue
        node = b
        while node['parent'] is not None and node['parent']['tag'] not in ('#root', 'main', 'body') \
                and not foreign(node['parent'], b):
            node = node['parent']
        start, end = node['start'], node['end']
        # a heading sibling right before it that names the AI quiz goes too
        sibs = node['parent']['children'] if node['parent'] else []
        i = sibs.index(node)
        if i > 0:
            prev = sibs[i - 1]
            between = src[prev['end']:start]
            if 'section-heading' in prev['attrs'].get('class', '') and \
                    re.search(r'AI|الذَّكَاء|الذكاء|اختبار جديد|اخْتِبَارٌ جَدِيدٌ', prev['text']) and \
                    not re.sub(r'<!--.*?-->', '', between, flags=re.S).strip():
                start = prev['start']
        # and the <!-- AI quiz --> comment line above it
        m = re.search(r'\n[ \t]*<!--[^>]*\bAI\b[^>]*-->[ \t]*\n[ \t]*$', src[:start], re.I)
        if m:
            start = m.start() + 1
        else:  # take the indentation of the cut's first line with it
            ls = src.rfind('\n', 0, start) + 1
            if not src[ls:start].strip():
                start = ls
        # swallow the trailing newline
        if src[end:end + 1] == '\n':
            end += 1
        cuts.append((start, end, node['tag'], node['attrs'].get('class', '') or node['attrs'].get('style', '')[:40]))
    return cuts


def main():
    out = subprocess.run(['git', 'ls-files', '-z', '*.html'], capture_output=True).stdout.decode('utf-8')
    pages = [p for p in out.split('\0') if p]
    done = skipped = 0
    for p in pages:
        src = io.open(p, encoding='utf-8').read()
        if 'generateAIQuiz' not in src:
            continue
        cuts = plan(src)
        new = src
        for start, end, tag, desc in sorted(cuts, reverse=True):
            new = new[:start] + new[end:]
        left = [w for w in ('generateAIQuiz', 'ai-quiz-target', 'الذَّكَاءِ الاصْطِنَاعِي',
                            'AI-Generated', 'Generate new quiz') if w in new]
        if not cuts or left:
            skipped += 1
            print('SKIP  %s  (cuts=%d, still present: %s)' % (p, len(cuts), left))
            continue
        done += 1
        removed = len(src) - len(new)
        print('%s  %s  -%d chars  [%s]' % ('CUT ' if WRITE else 'plan', p, removed,
                                           '; '.join('<%s %s>' % (t, d) for _, _, t, d in cuts)))
        if WRITE:
            io.open(p, 'w', encoding='utf-8', newline='').write(new)
    print('\n%d page(s) %s, %d skipped' % (done, 'cut' if WRITE else 'planned', skipped))
    return 1 if skipped else 0


if __name__ == '__main__':
    sys.exit(main())
