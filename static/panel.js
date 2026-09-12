// panel.js — WebSocket クライアントと UI 更新

let ws = null;
let reconnectTimer = null;

function esc(str) {
  return String(str || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// ---------------------------------------------------------------------------
// WebSocket 接続
// ---------------------------------------------------------------------------

function connect() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws`);

  ws.onopen = () => {
    setStatus(true, 'ライブ接続中');
    if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null; }
  };

  ws.onmessage = (ev) => {
    try {
      const data = JSON.parse(ev.data);
      if (data.type === 'analysis')  renderAnalysis(data.payload);
      if (data.type === 'transcript') renderTranscript(data.text);
      if (data.type === 'status')    renderStatus(data);
    } catch (e) { console.error('parse error', e); }
  };

  ws.onclose = () => {
    setStatus(false, '再接続中...');
    reconnectTimer = setTimeout(connect, 3000);
  };

  ws.onerror = () => ws.close();
}

// ---------------------------------------------------------------------------
// 状態表示
// ---------------------------------------------------------------------------

function setStatus(live, text) {
  document.getElementById('status-dot').className = 'status-dot' + (live ? ' live' : '');
  document.getElementById('status-text').textContent = text;
}

function setSpinner(visible) {
  document.getElementById('spinner').className = 'spinner' + (visible ? ' visible' : '');
}

// ---------------------------------------------------------------------------
// 分析結果レンダリング
// ---------------------------------------------------------------------------

function renderAnalysis(result) {
  setSpinner(false);

  // 状況
  const sit = result.situation || {};
  document.getElementById('topic-tag').textContent = `議題: ${esc(sit.topic || '-')}`;
  document.getElementById('mood-tag').textContent = `雰囲気: ${esc(sit.mood || '-')}`;
  document.getElementById('situation-summary').textContent = sit.summary || '-';

  // キーポイント
  const kps = result.keypoints || [];
  const list = document.getElementById('keypoints-list');
  if (!kps.length) {
    list.innerHTML = '<div class="empty-state">キーポイントなし</div>';
    return;
  }
  list.innerHTML = kps.map(kp => {
    const action = kp.action
      ? `<div class="kp-action"><span class="action-label">ACTION</span>${esc(kp.action)}</div>`
      : '';
    return `<div class="kp-item">
      <div class="kp-label">${esc(kp.label)}</div>
      <div class="kp-detail">${esc(kp.detail)}</div>
      ${action}
    </div>`;
  }).join('');

  // 更新時刻
  document.getElementById('updated-at').textContent = `最終更新: ${esc(result.updated_at || '-')}`;
}

function renderTranscript(text) {
  document.getElementById('transcript-text').textContent = text || '（無音）';
}

// ---------------------------------------------------------------------------
// パイプライン状態レンダリング
// ---------------------------------------------------------------------------

function renderStatus(s) {
  // 録音ドット
  const dot = document.getElementById('rec-dot');
  dot.className = 'rec-dot' + (s.capturing ? ' active' : '');

  // 録音状態テキスト
  const stateEl = document.getElementById('rec-state');
  stateEl.textContent = s.capturing ? '録音中' : '待機中';
  stateEl.className = 'rec-value ' + (s.capturing ? 'ok' : 'dim');

  // チャンク数
  document.getElementById('rec-chunks').textContent = s.chunk_count;

  // 最終受信
  document.getElementById('rec-last').textContent = s.last_chunk_at || '--';

  // STT
  const sttEl = document.getElementById('rec-stt');
  let sttText = '準備中';
  let sttCls  = 'dim';
  if (s.stt_ready) {
    if (s.stt_processing || s.analyzing) { sttText = s.analyzing ? '分析中' : '処理中'; sttCls = 'busy'; }
    else                                  { sttText = '待機中'; sttCls = 'ok'; }
  }
  sttEl.textContent = sttText;
  sttEl.className = 'rec-value ' + sttCls;

  // バッファ
  document.getElementById('rec-buf').textContent =
    s.buffer_chars.toLocaleString() + '文字';

  // 次の分析
  const nextEl = document.getElementById('rec-next');
  if (s.analyzing) {
    nextEl.textContent = '分析中...';
  } else if (s.buffer_chars === 0) {
    nextEl.textContent = '(音声待ち)';
  } else {
    nextEl.textContent = s.next_analysis_in > 0 ? `${s.next_analysis_in}秒後` : '間もなく';
  }

  // フッターのスピナーを分析中に連動
  setSpinner(s.analyzing);
}

// ---------------------------------------------------------------------------
// 手動分析トリガー
// ---------------------------------------------------------------------------

async function triggerAnalyze() {
  setSpinner(true);
  try {
    await fetch('/api/analyze', { method: 'POST' });
  } catch (e) {
    setSpinner(false);
  }
}

// ---------------------------------------------------------------------------
// 要約モーダル
// ---------------------------------------------------------------------------

function openModal(title, loadingText) {
  document.getElementById('modal-title').textContent = title;
  document.getElementById('summary-body').innerHTML = `<div class="summary-loading">${loadingText}</div>`;
  document.getElementById('modal-saved').textContent = '';
  document.getElementById('summary-modal').style.display = 'flex';
}

async function triggerSummary() {
  openModal('会議要約', '要約を生成中...');
  try {
    const res = await fetch('/api/summary', { method: 'POST' });
    const data = await res.json();
    if (data.status === 'error') {
      document.getElementById('summary-body').innerHTML =
        `<div class="summary-error">${esc(data.message)}</div>`;
      return;
    }
    renderSummary(data.result);
    document.getElementById('modal-saved').textContent = `保存: ${data.saved_to}`;
  } catch (e) {
    document.getElementById('summary-body').innerHTML =
      '<div class="summary-error">エラーが発生しました。サーバーログを確認してください。</div>';
  }
}

async function triggerImpression() {
  openModal('セミナー感想', '感想を生成中...');
  try {
    const res = await fetch('/api/impression', { method: 'POST' });
    const data = await res.json();
    if (data.status === 'error') {
      document.getElementById('summary-body').innerHTML =
        `<div class="summary-error">${esc(data.message)}</div>`;
      return;
    }
    renderImpression(data.result);
    document.getElementById('modal-saved').textContent = `保存: ${data.saved_to}`;
  } catch (e) {
    document.getElementById('summary-body').innerHTML =
      '<div class="summary-error">エラーが発生しました。サーバーログを確認してください。</div>';
  }
}

function renderImpression(r) {
  let html = `<div class="sum-section">
    <div class="sum-label">全体的な感想</div>
    <div class="sum-text">${esc(r.overall)}</div>
  </div>`;

  if (r.highlights && r.highlights.length) {
    html += `<div class="sum-section">
      <div class="sum-label">印象に残った点</div>
      <ul class="sum-list">${r.highlights.map(h => `<li>${esc(h)}</li>`).join('')}</ul>
    </div>`;
  }

  if (r.learnings && r.learnings.length) {
    html += `<div class="sum-section">
      <div class="sum-label">学びと気づき</div>
      <ul class="sum-list learning">${r.learnings.map(l => `<li>${esc(l)}</li>`).join('')}</ul>
    </div>`;
  }

  if (r.questions && r.questions.length) {
    html += `<div class="sum-section">
      <div class="sum-label">疑問・深掘りしたい点</div>
      <ul class="sum-list question">${r.questions.map(q => `<li>${esc(q)}</li>`).join('')}</ul>
    </div>`;
  }

  html += `<div class="sum-meta">生成: ${esc(r.generated_at)}</div>`;
  document.getElementById('summary-body').innerHTML = html;
}

function renderSummary(r) {
  let html = `<div class="sum-section">
    <div class="sum-label">概要</div>
    <div class="sum-text">${esc(r.overview)}</div>
  </div>`;

  if (r.decisions && r.decisions.length) {
    html += `<div class="sum-section">
      <div class="sum-label">決定事項</div>
      <ul class="sum-list">${r.decisions.map(d => `<li>${esc(d)}</li>`).join('')}</ul>
    </div>`;
  }

  if (r.action_items && r.action_items.length) {
    html += `<div class="sum-section">
      <div class="sum-label">アクションアイテム</div>
      <ul class="sum-list action">${r.action_items.map(a => `<li>${esc(a)}</li>`).join('')}</ul>
    </div>`;
  }

  if (r.next_steps) {
    html += `<div class="sum-section">
      <div class="sum-label">次のステップ</div>
      <div class="sum-text">${esc(r.next_steps)}</div>
    </div>`;
  }

  html += `<div class="sum-meta">生成: ${esc(r.generated_at)}</div>`;
  document.getElementById('summary-body').innerHTML = html;
}

function closeModal() {
  document.getElementById('summary-modal').style.display = 'none';
}

function handleOverlayClick(e) {
  if (e.target === document.getElementById('summary-modal')) closeModal();
}

// ---------------------------------------------------------------------------
// 起動
// ---------------------------------------------------------------------------

document.addEventListener('DOMContentLoaded', connect);
