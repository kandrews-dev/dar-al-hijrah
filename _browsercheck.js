// Load every page in real headless Chrome and report what only a browser sees.
//
//   node _browsercheck.js                 all tracked pages
//   node _browsercheck.js pages/x.html …  just these
//
// Static checks (_siteaudit.py) cannot see runtime failures. This drives Chrome
// over the DevTools protocol -- Node's built-in WebSocket, no npm packages --
// and records, per page:
//   exception   an uncaught JS error (the page's script stopped there)
//   console     console.error output
//   http        any request answered 4xx/5xx (a missing asset, font, script)
//   netfail     a request that failed outright
//   overflow    at a 390px phone width, content wider than the screen, which
//               makes the whole page scroll sideways; the widest offender named
//
// Then it USES the page (skip with --no-interact): answers every T/F and MCQ,
// flips the cards, opens the reveals, presses every button in <main>, then
// "Try again" — so an exception thrown by a click is caught too. Loading alone
// never found the T/F bug that threw on half of all answers.
//
// Self-test first: a page built to throw, 404 and overflow must produce all
// three, and the home page must not throw -- or the harness is wrong.
'use strict';
const { spawn, execFileSync } = require('child_process');
const fs = require('fs'), os = require('os'), path = require('path'), http = require('http');

const ROOT = __dirname;
const INTERACT = !process.argv.includes('--no-interact');
process.argv = process.argv.filter(a => a !== '--no-interact');
const PORT = 8765 + Math.floor(Math.random() * 500);
const CHROME = [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(p => fs.existsSync(p));
const sleep = ms => new Promise(r => setTimeout(r, ms));

function waitHttp(url, tries = 50) {
  return new Promise((res, rej) => {
    const go = n => http.get(url, r => { r.resume(); res(); })
      .on('error', () => n ? setTimeout(() => go(n - 1), 200) : rej(new Error('no server at ' + url)));
    go(tries);
  });
}

async function main() {
  if (!CHROME) throw new Error('no Chrome/Edge found');
  const server = spawn('python', ['-m', 'http.server', String(PORT), '--bind', '127.0.0.1'],
    { cwd: ROOT, stdio: 'ignore' });
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'bc-'));
  const chrome = spawn(CHROME, ['--headless=new', '--disable-gpu', '--no-first-run',
    '--no-default-browser-check', '--remote-debugging-port=0', '--user-data-dir=' + profile,
    'about:blank'], { stdio: 'ignore' });
  const cleanup = () => { try { chrome.kill(); } catch (e) {} try { server.kill(); } catch (e) {} };
  process.on('exit', cleanup);
  try {
    await waitHttp(`http://127.0.0.1:${PORT}/index.html`);
    let port;
    for (let i = 0; i < 100 && !port; i++) {
      try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n'); }
      catch (e) { await sleep(100); }
    }
    if (!port) throw new Error('Chrome did not open a debugging port');
    const ws = new WebSocket(`ws://127.0.0.1:${port[0]}${port[1]}`);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0;
    const pending = new Map(), listeners = new Map();
    ws.onmessage = ev => {
      const m = JSON.parse(ev.data);
      if (m.id && pending.has(m.id)) {
        const { res, rej } = pending.get(m.id); pending.delete(m.id);
        m.error ? rej(new Error(m.error.message)) : res(m.result);
      } else if (m.method && listeners.has(m.sessionId)) listeners.get(m.sessionId)(m);
    };
    const send = (method, params = {}, sessionId) => new Promise((res, rej) => {
      const id = ++seq; pending.set(id, { res, rej });
      ws.send(JSON.stringify({ id, method, params, sessionId }));
    });

    async function check(rel) {
      const url = `http://127.0.0.1:${PORT}/${rel}`;
      const { targetId } = await send('Target.createTarget', { url: 'about:blank' });
      const { sessionId } = await send('Target.attachToTarget', { targetId, flatten: true });
      const out = [];
      let loaded; const loadP = new Promise(r => { loaded = r; });
      listeners.set(sessionId, m => {
        const p = m.params;
        if (m.method === 'Runtime.exceptionThrown') {
          const d = p.exceptionDetails;
          out.push(['exception', (d.exception && d.exception.description || d.text).split('\n')[0]
            + (d.url ? ` @${d.url.replace(/^.*\/\/[^/]+\//, '')}:${d.lineNumber + 1}` : '')]);
        } else if (m.method === 'Runtime.consoleAPICalled' && p.type === 'error') {
          out.push(['console', p.args.map(a => a.value !== undefined ? a.value : a.description).join(' ').slice(0, 200)]);
        } else if (m.method === 'Network.responseReceived' && p.response.status >= 400) {
          out.push(['http', p.response.status + ' ' + p.response.url.replace(`http://127.0.0.1:${PORT}/`, '')]);
        } else if (m.method === 'Network.loadingFailed' && !p.canceled && p.errorText !== 'net::ERR_ABORTED') {
          out.push(['netfail', p.errorText]);
        } else if (m.method === 'Page.javascriptDialogOpening') {
          // an alert/confirm would block the page forever; accept and note it
          send('Page.handleJavaScriptDialog', { accept: true }, sessionId).catch(() => {});
        } else if (m.method === 'Page.loadEventFired') loaded();
      });
      await Promise.all(['Runtime', 'Network', 'Page'].map(d => send(d + '.enable', {}, sessionId)));
      await send('Emulation.setDeviceMetricsOverride',
        { width: 390, height: 844, deviceScaleFactor: 1, mobile: true }, sessionId);
      await send('Page.navigate', { url }, sessionId);
      await Promise.race([loadP, sleep(20000)]);
      await sleep(500);
      const { result } = await send('Runtime.evaluate', { returnByValue: true, expression: `(() => {
        const d = document.documentElement, W = d.clientWidth, over = d.scrollWidth - W;
        let worst = '', max = 0;
        if (over > 4) document.querySelectorAll('body *').forEach(e => {
          const r = e.getBoundingClientRect();
          const ok = getComputedStyle(e).position === 'fixed';
          if (!ok && r.width && r.right > W + 4 && r.width > max) {
            max = r.width;
            worst = e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') +
              (typeof e.className === 'string' && e.className.trim() ? '.' + e.className.trim().split(/\\s+/).join('.') : '') +
              ' (' + Math.round(r.width) + 'px)';
          }
        });
        return { over, worst };
      })()` }, sessionId);
      const o = result.value;
      if (o && o.over > 4) out.push(['overflow', `${o.over}px wider than a 390px screen; widest: ${o.worst}`]);
      if (INTERACT) {
        // Use the page the way a student does: answer every T/F and MCQ, flip
        // the cards, open the reveals, press every button in the lesson, then
        // "Try again". Any exception this throws lands in `out` via the
        // listener above. AI-quiz buttons are skipped (they call a remote API).
        await send('Runtime.evaluate', { awaitPromise: true, expression: `(async () => {
          const m = document.querySelector('main') || document.body;
          const click = el => { try { el.click(); } catch (e) {} };
          m.querySelectorAll('.tf-btn[data-val="true"]').forEach(click);
          m.querySelectorAll('.mcq-question').forEach(q => { const o = q.querySelector('.mcq-option'); o && click(o); });
          m.querySelectorAll('.vocab-card, details > summary').forEach(click);
          m.querySelectorAll('.fitb-blank').forEach(b => { b.value = 'x'; });
          m.querySelectorAll('button').forEach(b => {
            // skip the AI quiz (remote API) and next-lesson buttons (they leave the page)
            if (/generateAIQuiz|location/.test(b.getAttribute('onclick') || '')) return;
            if (b.closest('.tf-question, .mcq-question, .score-panel')) return;
            if (b.form && (b.type || 'submit') === 'submit') return;
            click(b);
          });
          await new Promise(r => setTimeout(r, 300));
          m.querySelectorAll('.score-panel button').forEach(click);
          await new Promise(r => setTimeout(r, 200));
        })()` }, sessionId);
      }
      listeners.delete(sessionId);
      await send('Target.closeTarget', { targetId });
      return out;
    }

    // ── self-test
    const probe = '_bc_selftest.html';
    fs.writeFileSync(path.join(ROOT, probe), '<!DOCTYPE html><html><body>' +
      '<div style="width:2000px">wide</div><img src="does-not-exist.png" alt="">' +
      '<main><button onclick="throw new Error(\'clickSelfTest\')">b</button></main>' +
      '<script>undefinedFunctionForSelfTest()</script></body></html>');
    let st;
    try { st = await check(probe); } finally { fs.unlinkSync(path.join(ROOT, probe)); }
    const kinds = new Set(st.map(x => x[0]));
    for (const k of ['exception', 'http', 'overflow'])
      if (!kinds.has(k)) throw new Error('SELF-TEST FAILED: seeded ' + k + ' not caught: ' + JSON.stringify(st));
    if (INTERACT && !st.some(x => /clickSelfTest/.test(x[1])))
      throw new Error('SELF-TEST FAILED: a click that throws was not caught: ' + JSON.stringify(st));
    const home = await check('index.html');
    if (home.some(x => x[0] === 'exception')) console.log('note: home page throws:', home);
    console.log('self-test: seeded exception, 404 and overflow all caught — harness trusted\n');

    // ── the crawl
    let rels = process.argv.slice(2);
    if (!rels.length) rels = execFileSync('git', ['ls-files', '*.html'], { cwd: ROOT, encoding: 'utf8' })
      .split('\n').filter(Boolean);
    const results = {};
    let next = 0;
    async function worker() {
      while (next < rels.length) {
        const rel = rels[next++];
        try { results[rel] = await check(rel); }
        catch (e) { results[rel] = [['harness', String(e.message)]]; }
      }
    }
    await Promise.all(Array.from({ length: 6 }, worker));

    const tally = {};
    for (const [rel, out] of Object.entries(results))
      for (const [k] of out) (tally[k] = tally[k] || new Set()).add(rel);
    console.log(`=== ${rels.length} pages loaded in headless Chrome ===`);
    for (const k of Object.keys(tally)) console.log(`  ${k.padEnd(10)} on ${tally[k].size} page(s)`);
    if (!Object.keys(tally).length) console.log('  nothing — every page loaded clean');
    for (const rel of Object.keys(results).sort())
      for (const [k, msg] of results[rel]) console.log(`${rel}  [${k}] ${msg}`);
    fs.writeFileSync(path.join(os.tmpdir(), 'browsercheck.json'), JSON.stringify(results, null, 1));
    ws.close();
    process.exitCode = Object.keys(tally).length ? 1 : 0;
  } finally {
    cleanup();
  }
}
main().catch(e => { console.error(e); process.exit(2); });
