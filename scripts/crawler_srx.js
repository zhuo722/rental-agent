// SRX full rental crawl. Run it in a browser tab on https://www.srx.com.sg (e.g. from the devtools console);
// results go to scripts/crawl_receiver.py on 127.0.0.1:8765, which writes data/raw/<run>/.
//
// Why in a browser tab: SRX (like the other portals) answers scripts with a Cloudflare challenge,
// so the crawl runs inside a normal browser session.
//
// Phase 1: list pages, one at a time (20 listings each; SRX ignores sort parameters, so a second
//          pass catches listings that moved between pages).
// Phase 2: every listing's detail page → fields, coordinates, description text, agent
//          name (kept only for redaction). Adaptive concurrency: starts with CONC_START parallel
//          requests and adds two every 20 s while nothing fails, up to CONC_MAX; any error or rate
//          limit halves it and backs off. A Cloudflare challenge STOPS the crawl (it is never bypassed).
// Resumable: on start it asks the receiver which pages and listings are already saved.
(() => {
  if (window.__srxCrawl && window.__srxCrawl.running) return 'already running';
  const RECV = 'http://127.0.0.1:8765';
  const LIST = '/singapore-property-listings/property-for-rent?page=';
  const CONC_START = 4, CONC_MAX = 8;
  const WORKER = `
    const sleep = ms => new Promise(r => setTimeout(r, ms));
    const S = {phase: 'start', pass: 0, pages: 0, ids: 0, details: 0, gone: 0, errors: 0, conc: 0, lastError: ''};
    let ORIGIN = '';
    const say = (type, extra) => postMessage(Object.assign({type, state: S}, extra || {}));
    async function get(path, tries = 5) {
      for (let a = 0; a < tries; a++) {
        try {
          const r = await fetch(ORIGIN + path, {credentials: 'same-origin'});
          const t = await r.text();
          if (r.status === 200 && !/<title>\\s*Just a moment/i.test(t)) return t;
          if (r.status === 404 || r.status === 410) return null;
          if (r.status === 403 || /Just a moment/i.test(t)) throw new Error('challenge');
          S.lastError = 'HTTP ' + r.status + ' ' + path;
        } catch (e) {
          if (e.message === 'challenge') throw e;
          S.lastError = String(e).slice(0, 200);
        }
        S.errors++;
        await sleep(Math.min(120000, 15000 * 2 ** a));
      }
      return undefined;
    }
    const strip = s => String(s || '').replace(/<br\\s*\\/?>/gi, '\\n').replace(/<\\/(p|div|li|h\\d)>/gi, '\\n')
      .replace(/<[^>]+>/g, ' ').replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
      .replace(/&quot;/g, '"').replace(/&#0?39;|&#x27;|&apos;/g, "'").replace(/[ \\t]+/g, ' ').replace(/ *\\n[ \\n]*/g, '\\n').trim();
    function parse(h, id) {
      const pick = re => (h.match(re) || [])[1];
      const kv = {};
      for (const m of h.matchAll(/listing-about-main-key[^>]*>([\\s\\S]*?)<\\/div>\\s*<div[^>]*listing-about-main-value[^>]*>([\\s\\S]*?)<\\/div>/g))
        kv[strip(m[1])] = strip(m[2]);
      let desc = null;
      const i = h.indexOf('class="listing-description');
      if (i >= 0) {
        const seg = h.slice(i, i + 60000), b = seg.indexOf('<body>'), e = seg.indexOf('</body>');
        desc = strip(b >= 0 && e > b ? seg.slice(b + 6, e) : seg.slice(seg.indexOf('>') + 1, seg.indexOf('</div>')));
      }
      return {id, title: strip(pick(/<title>([\\s\\S]*?)<\\/title>/)), price: +(pick(/itemprop=['"]price['"] content=['"](\\d+)/) || 0) || null,
              lat: +(pick(/id="listing-latitude" value="([-\\d.]+)"/) || 0) || null,
              lng: +(pick(/id="listing-longitude" value="([-\\d.]+)"/) || 0) || null,
              kv, desc, agent: strip(pick(/id="listing-gallery-header-agent-name">([\\s\\S]*?)<\\/div>/)), at: new Date().toISOString()};
    }
    async function detailsParallel(todo, start, max) {
      let next = 0, target = start, okRun = 0, stopped = false, buf = [];
      const flush = force => { if (buf.length >= 25 || (force && buf.length)) { say('append', {file: 'srx_det.jsonl', body: buf.join('\\n')}); buf = []; } };
      const ctl = setInterval(() => {
        if (okRun >= 40 && target < max) { target = Math.min(max, target + 2); okRun = 0; }
        S.conc = target;
        say('log', {msg: 'details ' + S.details + ' gone ' + S.gone + ' errors ' + S.errors + ' conc ' + target});
      }, 20000);
      async function lane(w) {
        while (!stopped) {
          if (w >= target) { await sleep(400); continue; }           // lanes above the current target wait
          const k = next++; if (k >= todo.length) return;
          const [id, slug] = todo[k];
          for (let a = 0; ; a++) {
            let st = 0, t = '';
            try { const r = await fetch(ORIGIN + '/listings/' + id + '/' + slug, {credentials: 'same-origin'}); st = r.status; t = await r.text(); }
            catch (e) { S.lastError = String(e).slice(0, 120); }
            if (st === 200 && !/<title>\\s*Just a moment/i.test(t)) { buf.push(JSON.stringify(parse(t, id))); S.details++; okRun++; break; }
            if (st === 404 || st === 410) { buf.push(JSON.stringify({id, gone: true, at: new Date().toISOString()})); S.gone++; break; }
            if (st === 403 || /Just a moment/i.test(t)) { stopped = true; S.lastError = 'challenge'; break; }
            S.errors++; okRun = 0; S.lastError = S.lastError || ('HTTP ' + st);
            target = Math.max(1, Math.floor(target / 2));               // back off: halve the parallelism
            if (a >= 5) { say('log', {msg: 'gave up ' + id + ' ' + S.lastError}); break; }
            await sleep(Math.min(60000, 4000 * 2 ** a));
          }
          flush(false);
        }
      }
      await Promise.all(Array.from({length: max}, (_, w) => lane(w)));
      clearInterval(ctl); flush(true);
      if (stopped) throw new Error('challenge');
    }
    onmessage = async ({data}) => {
      ORIGIN = data.origin;
      const known = new Map(data.known), detDone = new Set(data.detDone);
      try {
        for (let pass = 1; pass <= 2; pass++) {
          if (known.size >= data.total * 0.995) break;
          S.phase = 'list'; S.pass = pass;
          const before = known.size;
          let empty = 0;
          for (let p = 1; p <= data.maxPages && empty < 3; p++) {
            if (pass === 1 && data.pagesDone.includes(p)) continue;
            const h = await get(data.list + p);
            if (h === undefined) continue;
            const ids = h ? [...new Map([...h.matchAll(/\\/listings\\/(\\d+)\\/([a-z0-9-]+)/g)].map(m => [m[1], m[2]])).entries()] : [];
            empty = ids.length ? 0 : empty + 1;
            ids.forEach(([id, slug]) => known.set(id, slug));
            S.pages++; S.ids = known.size;
            say('append', {file: 'srx_pages.jsonl', body: JSON.stringify({page: p, pass, ids, at: new Date().toISOString()})});
            await sleep(500);
          }
          say('log', {msg: 'list pass ' + pass + ' done: +' + (known.size - before) + ' ids, total ' + known.size});
        }
        S.phase = 'detail';
        const todo = [...known].filter(([id]) => !detDone.has(id));
        say('log', {msg: 'detail phase: ' + todo.length + ' to fetch, start ' + data.concStart + ' lanes, max ' + data.concMax});
        await detailsParallel(todo, data.concStart, data.concMax);
        S.phase = 'done';
        say('finish');
      } catch (e) {
        S.phase = 'stopped'; S.lastError = String(e);
        say('log', {msg: 'STOPPED ' + S.lastError});
        say('finish');
      }
    };`;
  const post = (file, body) => fetch(RECV + '/append?file=' + file, {method: 'POST', mode: 'no-cors', body}).catch(() => {});
  window.__srxCrawl = {running: true, state: {}};
  (async () => {
    const done = async f => JSON.parse(await (await fetch(RECV + '/done?file=' + f)).text());
    const pagesDone = (await done('srx_pages.jsonl')).map(Number);
    const detDone = await done('srx_det.jsonl');
    const lines = await (await fetch(RECV + '/lines?file=srx_pages.jsonl')).text();
    const known = new Map();
    lines.split('\n').filter(Boolean).forEach(l => { try { JSON.parse(l).ids.forEach(([id, slug]) => known.set(id, slug)); } catch (e) {} });
    const total = +((document.title.match(/^(\d+)/) || [])[1] || 22378);
    const w = new Worker(URL.createObjectURL(new Blob([WORKER], {type: 'text/javascript'})));
    window.__srxCrawl.worker = w;
    w.onmessage = ({data: m}) => {
      window.__srxCrawl.state = m.state;
      if (m.type === 'append') post(m.file, m.body);
      else if (m.type === 'log') post('log.txt', new Date().toISOString() + ' ' + m.msg);
      else if (m.type === 'finish') {
        window.__srxCrawl.running = false;
        post('log.txt', new Date().toISOString() + ' FINISH ' + JSON.stringify(m.state))
          .then(() => fetch(RECV + '/finish', {method: 'POST', mode: 'no-cors', body: JSON.stringify(m.state)}).catch(() => {}));
      }
    };
    w.onerror = e => post('log.txt', new Date().toISOString() + ' WORKER ERROR ' + e.message);
    w.postMessage({origin: location.origin, list: LIST, maxPages: Math.ceil(total / 20) + 5, total, pagesDone, detDone,
                   known: [...known], concStart: CONC_START, concMax: CONC_MAX});
    post('log.txt', new Date().toISOString() + ' START total ' + total + ' resume pages ' + pagesDone.length +
         ' details ' + detDone.length + ' (parallel ' + CONC_START + '→' + CONC_MAX + ')');
  })();
  return 'started';
})();
