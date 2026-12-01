// Chạy bên trong trang Zalo Web. CHỈ đọc DOM hiển thị, không đụng cookie/storage.
(arg) => {
  const cfg = arg.cfg, S = cfg.selectors, what = arg.what;

  // Zalo dùng &nbsp; trong tên nhóm / tin nhắn -> đổi về khoảng trắng thường
  const txt = (el) => (el ? (el.innerText || el.textContent || '').replace(/ /g, ' ').trim() : '');
  const lines = (el) => txt(el).split('\n').map((s) => s.trim()).filter(Boolean);
  const TIME_RE = /^(vài giây|\d+\s*(giây|phút|giờ|ngày|tuần|tháng|năm)|hôm qua|\d{1,2}[:/]\d{1,2}([/]\d{2,4})?)/i;

  // Số tin chưa đọc. KHÔNG được lấy "dòng nào chỉ có số" vì sẽ nhầm với SỐ THÀNH VIÊN
  // (Zalo hiện số thành viên trong ảnh đại diện nhóm: <div class="a-child">46</div>).
  // Zalo vẽ số chưa đọc bằng font icon: <i class="fa fa-3_24_Line z-noti-badge__content">.
  function unreadOf(item) {
    const scope = item.querySelector(S.unread_scope) || null;
    const badge = scope && (scope.querySelector('.z-noti-badge') || scope);
    if (badge) {
      const t = txt(badge).replace(/\s+/g, '');
      if (/^\d{1,3}\+?$/.test(t)) return t;                       // badge có chữ số (nhiều chữ số / >99)
      for (const i of badge.querySelectorAll('i')) {                // số nằm trong tên class icon
        const m = (i.getAttribute('class') || '').match(/\bfa-(\d{1,3})(\+|plus)?_/);
        if (m) return m[1] + (m[2] ? '+' : '');
      }
      return '1';                                                   // chấm đỏ (--dot): chưa đọc nhưng không có số
    }
    // không có badge nhưng dòng tin đang ở trạng thái chưa đọc
    if (S.unread_flag && item.querySelector(S.unread_flag)) return '1';
    return '';
  }

  const pickAll = (root, cands) => {
    for (const s of cands || []) {
      try {
        const els = root.querySelectorAll(s);
        if (els.length) return { sel: s, els: [...els] };
      } catch (e) { /* selector sai cú pháp -> bỏ qua */ }
    }
    return { sel: null, els: [] };
  };
  const pickIn = (root, cands) => {
    for (const s of cands || []) {
      try {
        const el = root.querySelector(s);
        if (el && txt(el)) return el;
      } catch (e) { }
    }
    return null;
  };
  const matchesAny = (el, cands) => (cands || []).some((s) => {
    try { return el.matches(s) || !!el.closest(s) || !!el.querySelector(s); } catch (e) { return false; }
  });

  // ---------- danh sách hội thoại ----------
  function parseConv(item, index) {
    const ls = lines(item);
    const nameEl = pickIn(item, S.conv_name);
    const timeEl = pickIn(item, S.conv_time);
    const prevEl = pickIn(item, S.conv_preview);
    const name = nameEl ? txt(nameEl).split('\n')[0].trim() : (ls[0] || '');
    const time = timeEl ? txt(timeEl) : (ls.find((l) => TIME_RE.test(l)) || '');
    const unread = unreadOf(item);
    const preview = prevEl
      ? txt(prevEl).replace(/\s*\n\s*/g, ' ')
      : ls.filter((l) => l !== name && l !== time && l !== unread).join(' ');
    // Người gửi chỉ có ở nhóm ("Ánh Đào: nội dung"). Chat cá nhân: người gửi chính là tên hội thoại.
    const sndEl = pickIn(item, S.conv_sender);
    const sender = sndEl ? txt(sndEl).replace(/\s*:\s*$/, '').trim() : '';
    let text = preview;
    if (sender && preview.startsWith(sender)) text = preview.slice(sender.length).replace(/^\s*:\s*/, '');
    const multiAvatar = S.conv_group_flag ? !!item.querySelector(S.conv_group_flag) : false;
    const isGroup = multiAvatar || (!!sender && sender !== 'Bạn');
    return { index, name, time, unread, preview, sender, text, isGroup };
  }

  const conv = pickAll(document, S.conv_list_item);
  const loggedIn = conv.els.length > 0 ||
    (S.login_marker || []).some((s) => { try { return !!document.querySelector(s); } catch (e) { return false; } });

  if (what === 'list') {
    return { loggedIn, convSelector: conv.sel, conversations: conv.els.map(parseConv) };
  }

  // ---------- tin nhắn trong hội thoại đang mở ----------
  const titleEl = pickIn(document, S.active_title);
  const pane = pickIn(document, S.msg_container) || document;
  const msgs = pickAll(pane, S.msg_item);
  const out = [];
  let lastSender = '';
  for (const el of msgs.els.slice(-(cfg.max_pane_messages || 30))) {
    const mine = matchesAny(el, S.msg_mine);
    const senderEl = pickIn(el, S.msg_sender);
    if (senderEl) lastSender = txt(senderEl);
    const textEl = pickIn(el, S.msg_text);
    const timeEl = pickIn(el, S.msg_time);
    // Không có khung chữ (sticker / ảnh): đừng lấy cả khối, vì sẽ lẫn mã icon reaction "/-strong/-heart..." và giờ gửi
    let text;
    if (textEl) text = txt(textEl);
    else {
      const c = el.cloneNode(true);
      c.querySelectorAll('.message-reaction-container, .card-send-time, .message-sender-name-wrapper, .react-effect').forEach((n) => n.remove());
      text = (c.textContent || '').replace(/ /g, ' ').replace(/\s+/g, ' ').trim();
    }
    if (!text) continue;
    out.push({
      id: el.id || el.getAttribute('data-msg-id') || el.getAttribute('data-qid') || '',
      sender: mine ? 'Bạn' : lastSender,
      mine,
      text,
      time: timeEl ? txt(timeEl) : '',
    });
  }
  return { loggedIn, activeTitle: titleEl ? txt(titleEl).split('\n')[0] : '', msgSelector: msgs.sel, messages: out };
}
