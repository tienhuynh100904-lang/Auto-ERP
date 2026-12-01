// Chẩn đoán cấu trúc trang Zalo Web để hiệu chỉnh selector.
// Ảnh chụp DOM đã được làm sạch: bỏ script, link, src ảnh, giá trị ô nhập. Không đọc cookie/storage.
(arg) => {
  const cfg = arg.cfg, S = cfg.selectors;
  const clip = (s, n) => (s.length > n ? s.slice(0, n) + '…' : s);
  const key = (s) => (s || '').normalize('NFC').toLowerCase().replace(/\s+/g, '');

  function scrub(root) {
    root.querySelectorAll('script,style,noscript,canvas,video,audio,iframe,link,meta').forEach((e) => e.remove());
    for (const el of [root, ...root.querySelectorAll('*')]) {
      for (const a of ['src', 'srcset', 'href', 'data-src', 'value', 'xlink:href']) el.removeAttribute(a);
      const st = el.getAttribute('style');
      if (st && st.includes('url(')) el.setAttribute('style', st.replace(/url\([^)]*\)/g, 'url()'));
      if (el.tagName.toLowerCase() === 'path') el.removeAttribute('d');
    }
    return root;
  }
  const clean = (el) => scrub(el.cloneNode(true)).outerHTML;
  const cssPath = (el) => {
    const parts = [];
    for (let e = el, i = 0; e && e !== document.body && i < 7; e = e.parentElement, i++) {
      const cls = (e.getAttribute('class') || '').trim().split(/\s+/).filter(Boolean).slice(0, 3).join('.');
      const did = e.getAttribute('data-id');
      parts.unshift(e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (cls ? '.' + cls : '') + (did ? `[data-id="${did}"]` : ''));
    }
    return parts.join(' > ');
  };

  const counts = {};
  for (const [k, v] of Object.entries(S)) {
    counts[k] = (Array.isArray(v) ? v : [v]).map((s) => {
      try { return [s, document.querySelectorAll(s).length]; } catch (e) { return [s, 'selector lỗi']; }
    });
  }

  let convSel = null, items = [];
  for (const s of S.conv_list_item || []) {
    try { const els = document.querySelectorAll(s); if (els.length) { convSel = s; items = [...els]; break; } } catch (e) { }
  }
  let msgSel = null, msgs = [];
  for (const s of S.msg_item || []) {
    try { const els = document.querySelectorAll(s); if (els.length) { msgSel = s; msgs = [...els]; break; } } catch (e) { }
  }

  // Tìm tên các nhóm cần theo dõi trên trang -> biết selector tên + khung hội thoại
  const groupHits = [];
  for (const g of cfg.groups || []) {
    const k = key(g);
    let hit = null;
    for (const el of document.querySelectorAll('body *')) {
      const own = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join('');
      if (own && key(own) === k) { hit = el; break; }
    }
    groupHits.push(hit ? { group: g, path: cssPath(hit) } : { group: g, path: null });
  }

  // Các ô chỉ chứa số trong danh sách hội thoại (ứng viên badge "chưa đọc")
  const badgeCands = {};
  items.slice(0, 40).forEach((it) => {
    for (const el of it.querySelectorAll('*')) {
      if (el.children.length) continue;
      if (/^(\d{1,3}\+?|N)$/.test(txt(el))) {
        const p = cssPath(el).split(' > ').slice(-2).join(' > ');
        badgeCands[p] = (badgeCands[p] || 0) + 1;
      }
    }
  });
  function txt(el) { return (el.innerText || el.textContent || '').trim(); }

  return {
    host: location.hostname,
    title: document.title,
    counts,
    convSelector: convSel,
    convCount: items.length,
    convSamples: items.slice(0, 3).map((e) => clip(clean(e), 4000)),
    msgSelector: msgSel,
    msgCount: msgs.length,
    msgSamples: msgs.slice(-3).map((e) => clip(clean(e), 3000)),
    groupHits,
    unreadBadgeCandidates: Object.entries(badgeCands).map(([path, n]) => ({ path, n })),
    snapshot: clip(clean(document.body), 3000000),
  };
}
