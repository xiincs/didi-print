/**
 * 屏幕边缘「Agent 接管」特效。
 *
 * 这个窗口是一个全屏、透明、置顶、鼠标穿透、不抢焦点的覆盖层：
 * - 中间完全透明，越靠近屏幕四边越亮，形成矩形呼吸光晕；
 * - 带一圈旋转流光、四角括号和顶部状态胶囊；
 * - setContentProtection 让截图/OCR 看不到它，避免干扰桌面 Agent。
 */
export const OVERLAY_TITLE = '__didi_capture_overlay__';

export function overlayHtml(fontUrl?: string): string {
  const fontFace =
    fontUrl === undefined
      ? ''
      : "@font-face { font-family: 'Inter Variable'; src: url('" +
        fontUrl +
        "') format('woff2'); font-weight: 100 900; font-style: normal; font-display: swap; }";
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>${OVERLAY_TITLE}</title>
<style>
  ${fontFace}
  :root {
    --accent: 96, 165, 250;
    --accent-2: 139, 92, 246;
    --accent-3: 34, 211, 238;
    --panel: 9, 16, 34;
  }
  * { box-sizing: border-box; }
  html, body {
    width: 100%; height: 100%; margin: 0; overflow: hidden;
    background: transparent; pointer-events: none;
    font-family:
      'Inter Variable',
      'Noto Sans SC',
      'Source Han Sans SC',
      'Microsoft YaHei',
      'PingFang SC',
      system-ui,
      sans-serif;
    color: #f5f9ff;
    -webkit-font-smoothing: antialiased;
    user-select: none;
  }
  #stage {
    position: fixed; inset: 0; pointer-events: none;
    opacity: 0; transition: opacity 360ms ease;
  }
  #stage.visible { opacity: 1; }
  #stage[data-state="paused"] {
    --accent: 245, 158, 11;
    --accent-2: 251, 191, 36;
    --accent-3: 255, 224, 130;
  }
  #stage[data-state="done"] {
    --accent: 52, 211, 153;
    --accent-2: 16, 185, 129;
    --accent-3: 167, 243, 208;
  }
  #stage[data-state="error"] {
    --accent: 239, 68, 68;
    --accent-2: 244, 63, 94;
    --accent-3: 253, 164, 175;
  }

  /* 边缘暗角：让接管感更明确，同时不挡住屏幕中间内容 */
  .shade {
    position: absolute; inset: 0;
    background:
      linear-gradient(to bottom, rgba(3, 7, 18, .30) 0%, rgba(3, 7, 18, 0) 18%),
      linear-gradient(to top, rgba(3, 7, 18, .30) 0%, rgba(3, 7, 18, 0) 18%),
      linear-gradient(to right, rgba(3, 7, 18, .24) 0%, rgba(3, 7, 18, 0) 18%),
      linear-gradient(to left, rgba(3, 7, 18, .24) 0%, rgba(3, 7, 18, 0) 18%);
    animation: breathe 4.6s ease-in-out infinite reverse;
  }

  /* 矩形边缘光：中间纯透明，越靠近四边越亮 */
  .edge {
    position: absolute; inset: 0;
    background:
      linear-gradient(to bottom,
        rgba(var(--accent), .54) 0%,
        rgba(var(--accent), .20) 9%,
        rgba(var(--accent), 0) 26%),
      linear-gradient(to top,
        rgba(var(--accent-2), .54) 0%,
        rgba(var(--accent-2), .20) 9%,
        rgba(var(--accent-2), 0) 26%),
      linear-gradient(to right,
        rgba(var(--accent-3), .44) 0%,
        rgba(var(--accent-3), .16) 9%,
        rgba(var(--accent-3), 0) 26%),
      linear-gradient(to left,
        rgba(var(--accent-2), .44) 0%,
        rgba(var(--accent-2), .16) 9%,
        rgba(var(--accent-2), 0) 26%);
    box-shadow:
      inset 0 0 0 1px rgba(214, 238, 255, .30),
      inset 0 0 46px rgba(var(--accent), .22),
      inset 0 0 140px rgba(var(--accent-2), .12);
    animation: breathe 4.6s ease-in-out infinite;
    will-change: opacity;
  }
  .vignette {
    position: absolute; inset: 0;
    background: radial-gradient(ellipse at center,
      rgba(0, 0, 0, 0) 50%,
      rgba(var(--accent), .09) 76%,
      rgba(var(--accent-2), .24) 100%);
    animation: breathe 6.4s ease-in-out infinite reverse;
  }

  /* 沿屏幕边缘旋转的流光 */
  .sweep {
    position: absolute; inset: 0; padding: 2px;
    background: conic-gradient(from var(--angle),
      transparent 0deg, transparent 258deg,
      rgba(190, 230, 255, 0) 276deg,
      rgba(200, 238, 255, .82) 313deg,
      rgba(255, 255, 255, .96) 326deg,
      transparent 344deg, transparent 360deg);
    -webkit-mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0);
    -webkit-mask-composite: xor;
    mask-composite: exclude;
    animation: spin 7.5s linear infinite;
    opacity: .9;
  }
  .sweep.b {
    animation-duration: 11.5s;
    animation-direction: reverse;
    opacity: .42;
    background: conic-gradient(from var(--angle),
      transparent 0deg, transparent 286deg,
      rgba(196, 181, 253, .88) 326deg,
      transparent 346deg, transparent 360deg);
  }

  /* 四角括号 */
  .corner {
    position: absolute; width: 76px; height: 76px;
    border: 2px solid rgba(216, 241, 255, .62);
    filter: drop-shadow(0 0 10px rgba(var(--accent), .8));
    opacity: .85;
    animation: cornerPulse 4.6s ease-in-out infinite;
  }
  .corner.tl { top: 12px; left: 12px; border-right: none; border-bottom: none; border-radius: 18px 0 0 0; }
  .corner.tr { top: 12px; right: 12px; border-left: none; border-bottom: none; border-radius: 0 18px 0 0; }
  .corner.bl { bottom: 12px; left: 12px; border-right: none; border-top: none; border-radius: 0 0 0 18px; }
  .corner.br { bottom: 12px; right: 12px; border-left: none; border-top: none; border-radius: 0 0 18px 0; }

  /* 顶部状态胶囊 */
  .hud {
    position: absolute; top: 30px; left: 50%; transform: translateX(-50%);
    display: flex; flex-direction: column; align-items: center; gap: 10px;
    transition: opacity .45s ease, transform .45s ease;
  }
  .pill {
    display: flex; align-items: center; gap: 14px;
    min-width: 360px; max-width: min(780px, 82vw);
    padding: 13px 22px 13px 18px;
    border-radius: 999px;
    background: linear-gradient(135deg,
      rgba(var(--panel), .90),
      rgba(28, 18, 52, .84));
    border: 1px solid rgba(176, 214, 255, .34);
    box-shadow:
      0 16px 44px rgba(5, 20, 60, .48),
      inset 0 0 26px rgba(110, 170, 255, .12);
  }
  .dot {
    width: 12px; height: 12px; border-radius: 50%;
    background: rgb(var(--accent-3));
    box-shadow: 0 0 0 0 rgba(var(--accent-3), .55), 0 0 18px rgba(var(--accent-3), .9);
    animation: pulse 1.7s ease-out infinite;
    flex: none;
  }
  .text { min-width: 0; display: flex; flex-direction: column; gap: 3px; }
  .text strong {
    font-size: 17px; font-weight: 700; letter-spacing: .5px;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .text span {
    font-size: 12.5px; color: rgba(205, 225, 255, .82);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .timer {
    margin-left: auto; padding-left: 8px;
    font-family: inherit;
    font-size: 13px; color: rgba(190, 220, 255, .82);
    font-variant-numeric: tabular-nums;
    font-feature-settings: 'tnum' 1;
  }
  .bar {
    height: 3px; width: min(440px, 70vw);
    border-radius: 999px; overflow: hidden;
    background: rgba(140, 180, 255, .16);
  }
  .bar i {
    display: block; height: 100%; width: 38%;
    background: linear-gradient(90deg,
      transparent, rgba(var(--accent-3), .95),
      rgba(var(--accent-2), .95), transparent);
    animation: scan 1.9s linear infinite;
  }
  #stage[data-state="paused"] .bar i { animation-play-state: paused; }
  #stage[data-state="done"] .bar i {
    width: 100%; animation: none; background: rgba(var(--accent), .95);
  }
  #stage[data-state="error"] .bar i {
    width: 100%; animation: none; background: rgba(var(--accent), .92);
  }

  /* 底部接管标记 */
  .foot {
    position: absolute; bottom: 26px; left: 50%; transform: translateX(-50%);
    display: flex; align-items: center; gap: 10px;
    font-size: 12px; letter-spacing: 3px;
    color: rgba(190, 220, 255, .55);
    white-space: nowrap;
  }
  .foot::before, .foot::after {
    content: ""; width: 54px; height: 1px;
    background: linear-gradient(90deg, transparent, rgba(var(--accent-3), .7));
  }
  .foot::after { transform: scaleX(-1); }
  .foot b { color: rgba(232, 246, 255, .92); font-weight: 600; }

  @keyframes breathe { 0%, 100% { opacity: .58; } 50% { opacity: 1; } }
  @keyframes cornerPulse { 0%, 100% { opacity: .55; } 50% { opacity: .95; } }
  @keyframes pulse {
    0% { box-shadow: 0 0 0 0 rgba(var(--accent-3), .55), 0 0 16px rgba(var(--accent-3), .9); }
    70% { box-shadow: 0 0 0 14px rgba(var(--accent-3), 0), 0 0 20px rgba(var(--accent-3), .8); }
    100% { box-shadow: 0 0 0 0 rgba(var(--accent-3), 0), 0 0 16px rgba(var(--accent-3), .9); }
  }
  @keyframes scan { from { transform: translateX(-120%); } to { transform: translateX(320%); } }
  @keyframes spin { to { --angle: 360deg; } }
  @property --angle { syntax: '<angle>'; inherits: false; initial-value: 0deg; }

  @media (prefers-reduced-motion: reduce) {
    .shade, .edge, .vignette, .sweep, .dot, .corner, .bar i { animation: none !important; }
    .edge, .vignette, .corner { opacity: .9; }
  }
</style>
</head>
<body>
  <div id="stage" data-state="hidden">
    <div class="shade"></div>
    <div class="edge"></div>
    <div class="vignette"></div>
    <div class="sweep a"></div>
    <div class="sweep b"></div>
    <div class="corner tl"></div>
    <div class="corner tr"></div>
    <div class="corner bl"></div>
    <div class="corner br"></div>

    <div class="hud" id="hud">
      <div class="pill">
        <span class="dot"></span>
        <div class="text">
          <strong id="title">准备接管电脑</strong>
          <span id="detail">请松开鼠标键盘</span>
        </div>
        <span class="timer" id="timer">3</span>
      </div>
      <div class="bar"><i></i></div>
    </div>

    <div class="foot"><b>AI TAKEOVER</b> · 请勿操作鼠标键盘</div>
  </div>
<script>
(function () {
  var stage = document.getElementById('stage');
  var hud = document.getElementById('hud');
  var title = document.getElementById('title');
  var detail = document.getElementById('detail');
  var timer = document.getElementById('timer');
  var elapsedStarted = 0;
  var clock = null;
  var current = 'hidden';

  function stopClock() {
    if (clock !== null) { clearInterval(clock); clock = null; }
  }
  function setText(node, value) {
    if (typeof value === 'string' && value) { node.textContent = value; }
  }
  function startElapsed() {
    stopClock();
    elapsedStarted = Date.now();
    clock = setInterval(function () {
      var s = Math.floor((Date.now() - elapsedStarted) / 1000);
      timer.textContent = s >= 60
        ? Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0')
        : s + 's';
    }, 250);
  }
  function defaultTitle(state) {
    if (state === 'armed') return '准备接管电脑';
    if (state === 'running') return 'AI 正在接管电脑';
    if (state === 'paused') return '已暂停接管';
    if (state === 'done') return '读取完成';
    return '读取未完成';
  }
  function setState(payload) {
    if (!payload || typeof payload !== 'object') return;
    var state = String(payload.state || '');
    if (state !== 'armed' && state !== 'running' && state !== 'paused'
      && state !== 'done' && state !== 'error' && state !== 'hidden') {
      return;
    }
    if (state === 'hidden') {
      stage.classList.remove('visible');
      stopClock();
      current = 'hidden';
      return;
    }
    // 结束态之后迟到的进度消息不要把它拉回运行态。
    if (state === 'running' && (current === 'done' || current === 'error')) return;
    current = state;
    stage.dataset.state = state;
    stage.classList.add('visible');
    setText(title, payload.title || defaultTitle(state));
    setText(detail, payload.detail || payload.message);
    stopClock();
    if (state === 'armed') {
      var seconds = Number(payload.seconds);
      if (!isFinite(seconds)) seconds = 3;
      seconds = Math.max(1, Math.min(10, Math.round(seconds)));
      timer.textContent = String(seconds);
      clock = setInterval(function () {
        seconds -= 1;
        timer.textContent = seconds > 0 ? String(seconds) : '0';
        if (seconds <= 0) {
          stopClock();
          timer.textContent = '';
          if (current === 'armed') {
            stage.dataset.state = 'running';
            current = 'running';
            setText(title, 'AI 正在接管电脑');
            setText(detail, '请勿操作鼠标键盘');
            startElapsed();
          }
        }
      }, 1000);
    } else if (state === 'running') {
      startElapsed();
    } else if (state === 'paused') {
      timer.textContent = '';
    } else {
      timer.textContent = '';
    }
  }

  if (window.didiOverlay && typeof window.didiOverlay.onState === 'function') {
    window.didiOverlay.onState(setState);
  }
  stage.classList.remove('visible');
})();
</script>
</body>
</html>`;
}
