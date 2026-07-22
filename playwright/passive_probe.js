async (page) => {
  const context = page.context();
  const stateKey = '__codexTaobaoPassiveMonitorV1';
  const version = 1;
  const maxQueue = 2000;
  const safeDataFields = new Set([
    'auctionNumId', 'pageNo', 'pageSize', 'orderType', 'searchImpr',
    'expression', 'skuVids', 'rateSrc', 'rateType', 'foldFlag',
    'targetId', 'commentId', 'currentPage', 'pageSize'
  ]);

  let state = context[stateKey];
  if (!state || state.version !== version) {
    if (state?.pageListeners) {
      for (const [target, listener] of state.pageListeners)
        target.off('response', listener);
    }
    state = {
      version,
      sequence: 0,
      queue: [],
      pageListeners: new Map(),
      firstPage: null
    };
    context[stateKey] = state;
  }

  const pages = context.pages();
  let targetPage = pages[0] || page;

  const clone = value => {
    try {
      return JSON.parse(JSON.stringify(value));
    } catch {
      return null;
    }
  };

  const parseUrl = raw => {
    const match = String(raw || '').match(/^https?:\/\/([^/?#]+)([^?#]*)(?:\?([^#]*))?/i);
    if (!match)
      return null;
    const params = new Map();
    for (const part of String(match[3] || '').split('&')) {
      if (!part)
        continue;
      const index = part.indexOf('=');
      const key = index >= 0 ? part.slice(0, index) : part;
      const value = index >= 0 ? part.slice(index + 1) : '';
      try {
        params.set(decodeURIComponent(key.replace(/\+/g, ' ')), decodeURIComponent(value.replace(/\+/g, ' ')));
      } catch {
        params.set(key, value);
      }
    }
    return { hostname: match[1].toLowerCase(), pathname: match[2] || '/', params };
  };

  const productCandidates = [];
  for (let index = 0; index < pages.length; index += 1) {
    const candidate = pages[index];
    const parsed = parseUrl(candidate.url());
    if (!parsed || !(
      (parsed.hostname === 'detail.tmall.com' || parsed.hostname === 'item.taobao.com') &&
      parsed.pathname.endsWith('/item.htm') && parsed.params.get('id')
    ))
      continue;
    const view = await candidate.evaluate(() => {
      const visible = element => {
        const style = getComputedStyle(element);
        const rect = element.getBoundingClientRect();
        return style.display !== 'none' && style.visibility !== 'hidden' &&
          Number(style.opacity || 1) > 0 && rect.width > 0 && rect.height > 0;
      };
      const modalCards = [...document.querySelectorAll('[class*="Comment--"]')]
        .filter(element => !String(element.className || '').includes('changeCommentStyle'));
      const drawers = [...document.querySelectorAll('[class*="Drawer--"], [class*="CommonMask--"]')]
        .filter(visible);
      return {
        modal_open: modalCards.length > 0 && drawers.length > 0,
        comment_count: modalCards.length,
        reply_open: document.querySelectorAll('[class*="commentSection--"]').length > 0
      };
    }).catch(() => ({ modal_open: false, comment_count: 0, reply_open: false }));
    productCandidates.push({ candidate, index, view });
  }

  const openCommentCandidates = productCandidates
    .filter(entry => entry.view.modal_open)
    .sort((a, b) =>
      Number(b.view.reply_open) - Number(a.view.reply_open) ||
      b.view.comment_count - a.view.comment_count ||
      a.index - b.index
    );
  if (openCommentCandidates.length)
    targetPage = openCommentCandidates[0].candidate;
  else if (productCandidates.length === 1)
    targetPage = productCandidates[0].candidate;

  const parseJsonOrJsonp = text => {
    const trimmed = String(text || '').trim();
    if (!trimmed)
      return null;
    try {
      return JSON.parse(trimmed);
    } catch {}
    const start = trimmed.indexOf('(');
    const end = trimmed.lastIndexOf(')');
    if (start < 1 || end <= start)
      return null;
    try {
      return JSON.parse(trimmed.slice(start + 1, end));
    } catch {
      return null;
    }
  };

  const safeContext = rawUrl => {
    try {
      const url = parseUrl(rawUrl);
      if (!url)
        return {};
      let data = {};
      try {
        const parsed = JSON.parse(url.params.get('data') || '{}');
        for (const [key, value] of Object.entries(parsed)) {
          if (safeDataFields.has(key))
            data[key] = value;
        }
      } catch {}
      return {
        host: url.hostname,
        path: url.pathname,
        api: url.params.get('api') || '',
        data
      };
    } catch {
      return {};
    }
  };

  const attach = target => {
    if (state.pageListeners.has(target))
      return;
    const listener = async response => {
      try {
        if (target !== state.targetPage)
          return;
        const url = response.url();
        if (!/\/h5\/mtop\.[^/]*(rate|comment|interact|reply)[^/]*\//i.test(url))
          return;
        const payload = parseJsonOrJsonp(await response.text());
        if (!payload || typeof payload !== 'object' || Array.isArray(payload))
          return;
        const safe = safeContext(url);
        const endpoint = safe.api || safe.path.split('/').filter(Boolean)[1] || 'mtop.rate';
        const captureId = `${Date.now().toString(36)}-${(++state.sequence).toString(36)}`;
        state.queue.push({
          capture_id: captureId,
          endpoint,
          status: response.status(),
          page_url: target.url(),
          safe_context: safe,
          payload,
          captured_at: new Date().toISOString()
        });
        if (state.queue.length > maxQueue)
          state.queue.splice(0, state.queue.length - maxQueue);
      } catch {}
    };
    target.on('response', listener);
    state.pageListeners.set(target, listener);
  };

  state.targetPage = targetPage;
  attach(targetPage);
  for (const [target, listener] of [...state.pageListeners]) {
    if (target !== targetPage || target.isClosed()) {
      target.off('response', listener);
      state.pageListeners.delete(target);
    }
  }

  const url = targetPage.url();
  const title = await targetPage.title().catch(() => '');
  let itemId = '';
  let isProductPage = false;
  try {
    const parsed = parseUrl(url);
    if (!parsed)
      throw new Error('invalid URL');
    isProductPage = (
      (parsed.hostname === 'detail.tmall.com' || parsed.hostname === 'item.taobao.com') &&
      parsed.pathname.endsWith('/item.htm')
    );
    itemId = isProductPage ? (parsed.params.get('id') || '') : '';
  } catch {}

  if (!isProductPage || !itemId) {
    return {
      url, title, item_id: itemId, is_product_page: false,
      risk: false, risk_reason: '', comments: [], reply_panels: [],
      responses: [], queue_size: state.queue.length
    };
  }

  const result = await targetPage.evaluate(() => {
    const getFiber = element => {
      if (!element)
        return null;
      const key = Object.getOwnPropertyNames(element).find(name => name.startsWith('__reactFiber$'));
      return key ? element[key] : null;
    };
    const copy = value => {
      try { return JSON.parse(JSON.stringify(value)); } catch { return null; }
    };
    const commentsById = new Map();
    const cards = [...document.querySelectorAll('[class*="Comment--"]')]
      .filter(element => !String(element.className || '').includes('changeCommentStyle'));
    for (const card of cards) {
      let fiber = getFiber(card);
      let comment = null;
      let reviews = null;
      for (let depth = 0; fiber && depth < 25; depth += 1, fiber = fiber.return) {
        if (!comment && fiber.memoizedProps?.comment)
          comment = fiber.memoizedProps.comment;
        if (!reviews && Array.isArray(fiber.stateNode?.state?.reviews))
          reviews = fiber.stateNode.state.reviews;
      }
      for (const raw of reviews || (comment ? [comment] : [])) {
        const value = copy(raw);
        const id = String(value?.id || value?.commentId || '');
        if (id && !commentsById.has(id))
          commentsById.set(id, value);
      }
    }

    const panels = new Map();
    const replyNodes = [...document.querySelectorAll(
      '[class*="commentItemWrap--"], [class*="commentSection--"]'
    )];
    for (const node of replyNodes) {
      let fiber = getFiber(node);
      for (let depth = 0; fiber && depth < 20; depth += 1, fiber = fiber.return) {
        const props = fiber.memoizedProps;
        if (!Array.isArray(props?.list) || props.commentLens == null)
          continue;
        const list = copy(props.list) || [];
        const stack = [...list];
        let targetId = '';
        while (stack.length) {
          const entry = stack.shift();
          if (!entry || typeof entry !== 'object')
            continue;
          targetId ||= String(entry.targetId || '');
          if (Array.isArray(entry.replyList))
            stack.push(...entry.replyList);
        }
        if (targetId) {
          panels.set(targetId, {
            target_id: targetId,
            declared_count: Number(props.commentLens || 0),
            list
          });
        }
        break;
      }
    }

    const bodyText = (document.body?.innerText || '').slice(0, 20000);
    const patterns = [
      ['访问频繁', '访问频繁'], ['验证码', '验证码'], ['安全验证', '安全验证'],
      ['滑块', '滑块验证'], ['登录', '需要登录'], ['账号存在风险', '账号风险']
    ];
    let riskReason = '';
    for (const [needle, label] of patterns) {
      if (bodyText.includes(needle)) {
        if (needle === '登录' && !/请登录|登录后|重新登录/.test(bodyText))
          continue;
        riskReason = label;
        break;
      }
    }
    return {
      comments: [...commentsById.values()],
      reply_panels: [...panels.values()],
      risk: Boolean(riskReason),
      risk_reason: riskReason
    };
  });

  const responses = state.queue.filter(item => item.page_url.includes(`id=${itemId}`));
  return {
    url,
    title,
    item_id: itemId,
    is_product_page: true,
    risk: Boolean(result.risk),
    risk_reason: String(result.risk_reason || ''),
    comments: result.comments || [],
    reply_panels: result.reply_panels || [],
    responses: clone(responses) || [],
    queue_size: state.queue.length
  };
}
