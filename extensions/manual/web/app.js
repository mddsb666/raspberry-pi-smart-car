(() => {
  'use strict';

  const MAX_SPEED = 40;
  const BOOST_DELTA = 10;
  const HEARTBEAT_MS = 180;
  const CONTROL_TICK_MS = 45;
  const STATUS_POLL_MS = 1200;
  const ARROW_DEG_PER_SEC = 85;
  const COMPASS_PX_PER_DEG = 3.2;

  const DRIVE_CODES = new Set(['KeyW', 'KeyA', 'KeyS', 'KeyD']);
  const SHIFT_CODES = new Set(['ShiftLeft', 'ShiftRight']);
  const ARROW_CODES = new Set(['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight']);
  const GEAR_BY_CODE = { Digit1: 18, Digit2: 25, Digit3: 35 };

  const el = {
    cockpit: document.getElementById('cockpit'),
    viewport: document.getElementById('viewport'),
    video: document.getElementById('video-feed'),
    shutter: document.getElementById('shutter-flash'),
    modeBadge: document.getElementById('mode-badge'),
    metricFps: document.getElementById('metric-fps'),
    metricRtt: document.getElementById('metric-rtt'),
    metricGimbal: document.getElementById('metric-gimbal'),
    tempSep: document.getElementById('temp-sep'),
    tempWrap: document.getElementById('temp-wrap'),
    metricTemp: document.getElementById('metric-temp'),
    btnLock: document.getElementById('btn-lock'),
    btnLockText: document.getElementById('btn-lock-text'),
    btnCenter: document.getElementById('btn-center'),
    btnSnap: document.getElementById('btn-snap'),
    btnSettings: document.getElementById('btn-settings'),
    btnDrawerClose: document.getElementById('btn-drawer-close'),
    btnDrawerCenter: document.getElementById('btn-drawer-center'),
    btnReconnect: document.getElementById('btn-reconnect'),
    btnStop: document.getElementById('btn-stop'),
    btnFullscreen: document.getElementById('btn-fullscreen'),
    drawer: document.getElementById('settings-drawer'),
    drawerGimbalSection: document.getElementById('drawer-gimbal-section'),
    compassShell: document.getElementById('compass-shell'),
    compassTape: document.getElementById('compass-tape'),
    hudPanVal: document.getElementById('hud-pan-val'),
    pitchShell: document.getElementById('pitch-shell'),
    pitchTicks: document.getElementById('pitch-ticks'),
    pitchHome: document.getElementById('pitch-home'),
    pitchNeedle: document.getElementById('pitch-needle'),
    hudTiltVal: document.getElementById('hud-tilt-val'),
    barLeft: document.getElementById('bar-left'),
    barRight: document.getElementById('bar-right'),
    valLeft: document.getElementById('val-left'),
    valRight: document.getElementById('val-right'),
    drivePill: document.getElementById('drive-pill'),
    driveSub: document.getElementById('drive-sub'),
    speedSlider: document.getElementById('speed-slider'),
    speedReadout: document.getElementById('speed-readout'),
    offlineTitle: document.getElementById('offline-title'),
    offlineDesc: document.getElementById('offline-desc'),
    toast: document.getElementById('toast'),
    optSensitivity: document.getElementById('opt-sensitivity'),
    optSensitivityVal: document.getElementById('opt-sensitivity-val'),
    optRevPan: document.getElementById('opt-rev-pan'),
    optRevTilt: document.getElementById('opt-rev-tilt'),
    optHud: document.getElementById('opt-hud'),
    optPan: document.getElementById('opt-pan'),
    optPanVal: document.getElementById('opt-pan-val'),
    optTilt: document.getElementById('opt-tilt'),
    optTiltVal: document.getElementById('opt-tilt-val'),
    optQuality: document.getElementById('opt-quality'),
    optQualityVal: document.getElementById('opt-quality-val'),
    keycaps: Array.from(document.querySelectorAll('.keycap[data-key]')),
    gearButtons: Array.from(document.querySelectorAll('.gear-btn[data-gear]')),
  };

  const state = {
    pressed: new Set(),
    touchPressed: new Set(),
    arrows: new Set(),
    baseSpeed: 25,
    sensitivity: 0.18,
    pendingPan: 0,
    pendingTilt: 0,
    dragging: false,
    dragPointerId: null,
    lastPointerX: 0,
    lastPointerY: 0,
    pointerLocked: false,
    cameraReady: false,
    streamConnected: false,
    hasEverInteracted: false,
    inFlight: false,
    lastSentDriveKey: '0,0,25',
    lastSentDriveAt: 0,
    controlSeq: 0,
    lastAppliedSeq: 0,
    lastTickAt: performance.now(),
    rttMs: null,
    toastTimer: null,
    reconnectTimer: null,
    compassBuiltKey: '',
    gimbal: {
      available: true,
      pan: 80,
      tilt: 10,
      target_pan: 80,
      target_tilt: 10,
      pan_min: 10,
      pan_max: 150,
      pan_center: 80,
      tilt_min: 0,
      tilt_max: 50,
      tilt_center: 10,
      reverse_pan: true,
      reverse_tilt: true,
    },
  };

  function showToast(message, isError = false) {
    el.toast.textContent = message;
    el.toast.classList.toggle('is-error', isError);
    el.toast.classList.add('is-visible');
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => {
      el.toast.classList.remove('is-visible');
    }, 2200);
  }

  function markInteracted() {
    if (!state.hasEverInteracted) {
      state.hasEverInteracted = true;
      el.cockpit.classList.add('is-active-session');
    }
  }

  // ==================== 光学罗盘 & 俯仰尺绘制 ====================
  function buildCompassAndPitch(g) {
    const key = `${g.pan_min}:${g.pan_max}:${g.pan_center}:${g.tilt_min}:${g.tilt_max}:${g.tilt_center}`;
    if (key === state.compassBuiltKey) return;
    state.compassBuiltKey = key;

    el.compassTape.innerHTML = '';
    const minP = Math.round(g.pan_min);
    const maxP = Math.round(g.pan_max);
    const centerP = Math.round(g.pan_center);
    for (let deg = minP; deg <= maxP; deg += 5) {
      const tick = document.createElement('div');
      const isHome = Math.abs(deg - centerP) < 1;
      const isMajor = isHome || deg % 15 === 0;
      tick.className = 'compass-tick' + (isMajor ? ' is-major' : '') + (isHome ? ' is-home' : '');
      tick.style.left = `${(deg - centerP) * COMPASS_PX_PER_DEG}px`;
      const bar = document.createElement('span');
      bar.className = 'compass-tick-bar';
      tick.appendChild(bar);
      if (isMajor) {
        const num = document.createElement('span');
        num.className = 'compass-tick-num';
        num.textContent = isHome ? '中' : `${deg}°`;
        tick.appendChild(num);
      }
      el.compassTape.appendChild(tick);
    }

    el.pitchTicks.innerHTML = '';
    const minT = g.tilt_min;
    const maxT = g.tilt_max;
    const spanT = Math.max(1, maxT - minT);
    for (let deg = Math.ceil(minT / 5) * 5; deg <= maxT; deg += 5) {
      const tick = document.createElement('div');
      tick.className = 'pitch-tick' + (deg % 10 === 0 ? ' is-major' : '');
      const pct = ((deg - minT) / spanT) * 100;
      tick.style.top = `${pct}%`;
      el.pitchTicks.appendChild(tick);
    }
    const homePct = ((g.tilt_center - minT) / spanT) * 100;
    el.pitchHome.style.top = `calc(10px + ${homePct * 0.01} * (100% - 20px))`;

    el.optPan.min = g.pan_min;
    el.optPan.max = g.pan_max;
    el.optTilt.min = g.tilt_min;
    el.optTilt.max = g.tilt_max;
  }

  function renderGimbal(g) {
    Object.assign(state.gimbal, g);
    buildCompassAndPitch(state.gimbal);

    const available = Boolean(state.gimbal.available);
    el.compassShell.hidden = !available;
    el.pitchShell.hidden = !available;
    el.drawerGimbalSection.hidden = !available;
    el.btnLock.disabled = !available;
    el.btnCenter.disabled = !available;

    const pan = typeof state.gimbal.target_pan === 'number' ? state.gimbal.target_pan : state.gimbal.pan;
    const tilt = typeof state.gimbal.target_tilt === 'number' ? state.gimbal.target_tilt : state.gimbal.tilt;
    const panText = `${Math.round(pan)}°`;
    const tiltText = `${Math.round(tilt)}°`;

    el.hudPanVal.textContent = panText;
    el.hudTiltVal.textContent = tiltText;
    el.metricGimbal.textContent = available ? `左 ${panText} · 仰 ${tiltText}` : '云台未接入';

    const offsetPx = (pan - state.gimbal.pan_center) * COMPASS_PX_PER_DEG;
    el.compassTape.style.transform = `translateX(${-offsetPx}px)`;

    const spanT = Math.max(1, state.gimbal.tilt_max - state.gimbal.tilt_min);
    const tiltRatio = Math.max(0, Math.min(1, (tilt - state.gimbal.tilt_min) / spanT));
    el.pitchNeedle.style.top = `calc(10px + ${tiltRatio} * (100% - 20px))`;

    if (document.activeElement !== el.optPan) {
      el.optPan.value = Math.round(pan);
      el.optPanVal.textContent = panText;
    }
    if (document.activeElement !== el.optTilt) {
      el.optTilt.value = Math.round(tilt);
      el.optTiltVal.textContent = tiltText;
    }
    el.optRevPan.checked = !state.gimbal.reverse_pan;
    el.optRevTilt.checked = !state.gimbal.reverse_tilt;
  }

  function renderTorqueBar(barEl, valEl, pwm, boosted) {
    const pct = Math.min(100, (Math.abs(pwm) / MAX_SPEED) * 100);
    const halfPct = pct / 2;
    if (pwm >= 0) {
      barEl.style.top = `${50 - halfPct}%`;
      barEl.style.height = `${halfPct}%`;
      barEl.classList.remove('is-reverse');
    } else {
      barEl.style.top = '50%';
      barEl.style.height = `${halfPct}%`;
      barEl.classList.add('is-reverse');
    }
    barEl.classList.toggle('is-boost', boosted && pwm > 0);
    valEl.textContent = String(pwm);
  }

  function renderDrive(driveInfo) {
    const left = driveInfo.left || 0;
    const right = driveInfo.right || 0;
    const moving = left !== 0 || right !== 0;
    const boosted = isBoostHeld();
    el.cockpit.classList.toggle('is-moving', moving);
    el.drivePill.textContent = moving
      ? `${driveInfo.label} · ${driveInfo.active_speed || state.baseSpeed}%${boosted ? ' 加速' : ''}`
      : '待命停车';
    el.driveSub.textContent = `L ${left}% · R ${right}%`;
    renderTorqueBar(el.barLeft, el.valLeft, left, boosted);
    renderTorqueBar(el.barRight, el.valRight, right, boosted);
  }

  function renderSpeedControls(speed) {
    state.baseSpeed = speed;
    el.speedSlider.value = String(speed);
    el.speedReadout.textContent = `${speed}%`;
    for (const btn of el.gearButtons) {
      btn.classList.toggle('is-active', Number(btn.dataset.gear) === speed);
    }
  }

  function syncKeycaps() {
    for (const cap of el.keycaps) {
      const code = cap.dataset.key;
      const active =
        code === 'ShiftLeft'
          ? isBoostHeld()
          : state.pressed.has(code) || state.touchPressed.has(code);
      cap.classList.toggle('is-pressed', active);
    }
  }

  // ==================== 运动矢量计算 ====================
  function isBoostHeld() {
    for (const code of SHIFT_CODES) {
      if (state.pressed.has(code) || state.touchPressed.has(code)) return true;
    }
    return false;
  }

  function getDriveVector() {
    const active = new Set([...state.pressed, ...state.touchPressed]);
    const throttle = (active.has('KeyW') ? 1 : 0) - (active.has('KeyS') ? 1 : 0);
    const steer = (active.has('KeyD') ? 1 : 0) - (active.has('KeyA') ? 1 : 0);
    const speed = Math.min(MAX_SPEED, state.baseSpeed + (isBoostHeld() ? BOOST_DELTA : 0));
    return { throttle, steer, speed };
  }

  // ==================== 通信与低延迟控制环 ====================
  async function postJson(url, body, { keepalive = false } = {}) {
    const started = performance.now();
    const response = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      cache: 'no-store',
      keepalive,
    });
    state.rttMs = Math.round(performance.now() - started);
    el.metricRtt.textContent = `${state.rttMs} ms`;
    const data = await response.json().catch(() => ({}));
    return { status: response.status, ok: response.ok, data };
  }

  function emergencyStop(reasonToast) {
    state.pressed.clear();
    state.touchPressed.clear();
    state.arrows.clear();
    syncKeycaps();
    state.controlSeq += 1;
    state.lastAppliedSeq = state.controlSeq;
    state.lastSentDriveKey = `0,0,${state.baseSpeed}`;
    state.lastSentDriveAt = performance.now();
    renderDrive({ left: 0, right: 0, label: '停车', active_speed: state.baseSpeed });
    postJson('/api/control', { throttle: 0, steer: 0 }, { keepalive: true }).catch(() => {});
    if (reasonToast) showToast(reasonToast);
  }

  async function sendControlTick() {
    const now = performance.now();
    const dtSec = Math.min(0.1, Math.max(0.01, (now - state.lastTickAt) / 1000));
    state.lastTickAt = now;

    // 方向键持续微调云台
    if (state.arrows.size > 0 && state.gimbal.available) {
      const step = ARROW_DEG_PER_SEC * dtSec;
      if (state.arrows.has('ArrowRight')) state.pendingPan += step;
      if (state.arrows.has('ArrowLeft')) state.pendingPan -= step;
      if (state.arrows.has('ArrowDown')) state.pendingTilt += step;
      if (state.arrows.has('ArrowUp')) state.pendingTilt -= step;
    }

    const { throttle, steer, speed } = getDriveVector();
    const driveKey = `${throttle},${steer},${speed}`;
    const moving = throttle !== 0 || steer !== 0;
    const driveChanged = driveKey !== state.lastSentDriveKey;
    const heartbeatDue = moving && (now - state.lastSentDriveAt >= HEARTBEAT_MS);
    const hasGimbalDelta =
      state.gimbal.available &&
      (Math.abs(state.pendingPan) >= 0.2 || Math.abs(state.pendingTilt) >= 0.2);

    if (!driveChanged && !heartbeatDue && !hasGimbalDelta) return;
    if (state.inFlight && !(driveChanged && !moving)) return;

    const payload = {};
    if (driveChanged || heartbeatDue) {
      payload.throttle = throttle;
      payload.steer = steer;
      payload.speed = speed;
    }
    let sentPan = 0;
    let sentTilt = 0;
    if (hasGimbalDelta) {
      sentPan = Math.max(-40, Math.min(40, state.pendingPan));
      sentTilt = Math.max(-40, Math.min(40, state.pendingTilt));
      state.pendingPan -= sentPan;
      state.pendingTilt -= sentTilt;
      payload.dpan = Number(sentPan.toFixed(2));
      payload.dtilt = Number(sentTilt.toFixed(2));
    }

    const seq = ++state.controlSeq;
    state.inFlight = true;
    try {
      const res = await postJson('/api/control', payload);
      if (driveChanged || heartbeatDue) {
        state.lastSentDriveKey = driveKey;
        state.lastSentDriveAt = performance.now();
      }
      if (seq < state.lastAppliedSeq) return;
      state.lastAppliedSeq = seq;
      if (res.ok) {
        if (res.data.drive) renderDrive(res.data.drive);
        if (res.data.gimbal) renderGimbal(res.data.gimbal);
      } else if (res.status === 503) {
        state.pressed.clear();
        state.touchPressed.clear();
        syncKeycaps();
        state.lastSentDriveKey = `0,0,${state.baseSpeed}`;
        if (res.data.drive) renderDrive(res.data.drive);
        showToast('摄像头画面中断，小车已自动停车', true);
      }
    } catch (_err) {
      // 保留未发出的云台增量；网络中断由服务端看门狗自动停车
      state.pendingPan += sentPan;
      state.pendingTilt += sentTilt;
    } finally {
      if (seq >= state.controlSeq) {
        state.inFlight = false;
      }
    }
  }

  async function setBaseSpeed(speed) {
    const clamped = Math.max(10, Math.min(MAX_SPEED, Math.round(speed)));
    renderSpeedControls(clamped);
    try {
      const res = await postJson('/api/speed', { speed: clamped });
      if (res.ok && res.data.drive) {
        renderSpeedControls(res.data.drive.speed);
        renderDrive(res.data.drive);
      }
    } catch (_err) {
      showToast('速度设置发送失败', true);
    }
  }

  async function centerGimbal() {
    if (!state.gimbal.available) return;
    state.pendingPan = 0;
    state.pendingTilt = 0;
    markInteracted();
    try {
      const res = await postJson('/api/gimbal', { center: true });
      if (res.ok && res.data.gimbal) {
        renderGimbal(res.data.gimbal);
        showToast(`云台已回中 (${Math.round(res.data.gimbal.pan_center)}°, ${Math.round(res.data.gimbal.tilt_center)}°)`);
      }
    } catch (_err) {
      showToast('云台回中指令发送失败', true);
    }
  }

  // ==================== 视频流连接与自愈 ====================
  function connectStream() {
    clearTimeout(state.reconnectTimer);
    el.offlineTitle.textContent = '正在接入小车摄像头画面';
    el.offlineDesc.textContent = '确认电脑与树莓派在同一热点下，画面就绪后即可开始行驶。';
    el.video.src = `/stream?t=${Date.now()}`;
  }

  el.video.addEventListener('load', () => {
    state.streamConnected = true;
    el.cockpit.classList.add('has-video');
  });

  el.video.addEventListener('error', () => {
    state.streamConnected = false;
    el.cockpit.classList.remove('has-video');
    el.offlineTitle.textContent = '摄像头画面已断开';
    el.offlineDesc.textContent = '正在自动重连，期间车辆保持停车状态。';
    clearTimeout(state.reconnectTimer);
    state.reconnectTimer = setTimeout(connectStream, 1500);
  });

  async function pollStatus() {
    try {
      const reply = await fetch('/api/status', { cache: 'no-store' });
      if (!reply.ok) throw new Error('status error');
      const data = await reply.json();

      const cam = data.camera || {};
      const sys = data.system || {};
      const wasReady = state.cameraReady;
      state.cameraReady = Boolean(cam.ready);

      el.cockpit.classList.toggle('is-offline', !state.cameraReady);
      el.cockpit.classList.toggle('is-demo', Boolean(sys.demo) && state.cameraReady);
      el.cockpit.classList.toggle('is-online', !sys.demo && state.cameraReady);
      el.modeBadge.textContent = !state.cameraReady ? '无画面' : (sys.demo ? '3D 演示' : '实车在线');

      el.metricFps.textContent = state.cameraReady ? `${Math.round(cam.fps || 0)} FPS` : '-- FPS';
      if (sys.temp_c !== null && sys.temp_c !== undefined) {
        el.tempSep.hidden = false;
        el.tempWrap.hidden = false;
        el.metricTemp.textContent = `${sys.temp_c.toFixed(1)}°C`;
      }

      if (data.drive) {
        if (!state.inFlight && state.pressed.size === 0 && state.touchPressed.size === 0) {
          renderDrive(data.drive);
        }
        if (document.activeElement !== el.speedSlider) {
          renderSpeedControls(data.drive.speed);
        }
      }
      if (data.gimbal) {
        renderGimbal(data.gimbal);
      }
      if (typeof cam.quality === 'number' && document.activeElement !== el.optQuality) {
        el.optQuality.value = String(cam.quality);
        el.optQualityVal.textContent = String(cam.quality);
      }

      if (!wasReady && state.cameraReady && !state.streamConnected) {
        connectStream();
      }
      if (!state.cameraReady) {
        el.cockpit.classList.remove('has-video');
        el.offlineTitle.textContent = '等待树莓派摄像头就绪';
        el.offlineDesc.textContent = '画面恢复前行驶指令会被安全拦截，防止盲开。';
      }
    } catch (_err) {
      state.cameraReady = false;
      el.cockpit.classList.add('is-offline');
      el.cockpit.classList.remove('is-online', 'is-demo', 'has-video');
      el.modeBadge.textContent = '已断线';
      el.metricFps.textContent = '-- FPS';
      el.metricRtt.textContent = '-- ms';
    }
  }

  // ==================== 鼠标视角：指针锁定 + 拖拽转动 ====================
  function togglePointerLock() {
    if (!state.gimbal.available) return;
    if (document.pointerLockElement === el.viewport) {
      document.exitPointerLock();
      return;
    }
    if (typeof el.viewport.requestPointerLock === 'function') {
      try {
        const maybePromise = el.viewport.requestPointerLock();
        if (maybePromise && typeof maybePromise.catch === 'function') {
          maybePromise.catch(() => showToast('浏览器未允许锁定指针，请直接按住画面拖动转云台'));
        }
      } catch (_err) {
        showToast('请直接按住画面拖动转动云台');
      }
    } else {
      showToast('当前设备不支持指针锁定，可直接拖动画面转云台');
    }
  }

  document.addEventListener('pointerlockchange', () => {
    const locked = document.pointerLockElement === el.viewport;
    state.pointerLocked = locked;
    el.cockpit.classList.toggle('is-locked', locked);
    el.btnLockText.textContent = locked ? '按 ESC 释放视角' : '锁定鼠标视角';
    if (locked) {
      markInteracted();
      closeDrawer();
      showToast('鼠标视角已锁定 · 移动鼠标控制云台，按 ESC 退出');
    }
  });

  el.viewport.addEventListener('mousemove', (event) => {
    if (!state.pointerLocked || !state.gimbal.available) return;
    const dx = event.movementX || 0;
    const dy = event.movementY || 0;
    if (dx === 0 && dy === 0) return;
    markInteracted();
    state.pendingPan += dx * state.sensitivity;
    state.pendingTilt += dy * state.sensitivity;
  });

  el.viewport.addEventListener('pointerdown', (event) => {
    if (event.target.closest('.drawer, .drive-cluster, .offline-overlay')) return;
    if (event.button === 1) {
      event.preventDefault();
      centerGimbal();
      return;
    }
    if (event.button !== 0 || state.pointerLocked || !state.gimbal.available) return;
    state.dragging = true;
    state.dragPointerId = event.pointerId;
    state.lastPointerX = event.clientX;
    state.lastPointerY = event.clientY;
    el.viewport.classList.add('is-dragging');
    el.viewport.setPointerCapture(event.pointerId);
    markInteracted();
  });

  el.viewport.addEventListener('pointermove', (event) => {
    if (!state.dragging || event.pointerId !== state.dragPointerId) return;
    const dx = event.clientX - state.lastPointerX;
    const dy = event.clientY - state.lastPointerY;
    state.lastPointerX = event.clientX;
    state.lastPointerY = event.clientY;
    state.pendingPan += dx * state.sensitivity * 1.15;
    state.pendingTilt += dy * state.sensitivity * 1.15;
  });

  function endDrag(event) {
    if (!state.dragging || event.pointerId !== state.dragPointerId) return;
    state.dragging = false;
    state.dragPointerId = null;
    el.viewport.classList.remove('is-dragging');
  }

  el.viewport.addEventListener('pointerup', endDrag);
  el.viewport.addEventListener('pointercancel', endDrag);
  el.viewport.addEventListener('dblclick', (event) => {
    if (event.target.closest('.drawer, .drive-cluster, .offline-overlay')) return;
    togglePointerLock();
  });

  // ==================== 键盘与屏幕键帽事件 ====================
  function isTypingTarget(target) {
    if (!target) return false;
    const tag = target.tagName;
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
  }

  window.addEventListener('keydown', (event) => {
    if (isTypingTarget(event.target) && event.code !== 'Escape') return;

    if (event.code === 'Space') {
      event.preventDefault();
      emergencyStop('已急停');
      return;
    }

    if (DRIVE_CODES.has(event.code) || SHIFT_CODES.has(event.code)) {
      event.preventDefault();
      markInteracted();
      if (!state.pressed.has(event.code)) {
        state.pressed.add(event.code);
        syncKeycaps();
        sendControlTick();
      }
      return;
    }

    if (ARROW_CODES.has(event.code)) {
      event.preventDefault();
      markInteracted();
      state.arrows.add(event.code);
      return;
    }

    if (event.repeat) return;

    if (event.code === 'KeyR') {
      event.preventDefault();
      centerGimbal();
    } else if (event.code === 'KeyF') {
      event.preventDefault();
      togglePointerLock();
    } else if (event.code === 'KeyP') {
      event.preventDefault();
      takeSnapshot();
    } else if (event.code in GEAR_BY_CODE) {
      event.preventDefault();
      setBaseSpeed(GEAR_BY_CODE[event.code]);
      showToast(`已切换速度至 ${GEAR_BY_CODE[event.code]}%`);
    } else if (event.code === 'Equal' || event.code === 'NumpadAdd') {
      event.preventDefault();
      setBaseSpeed(state.baseSpeed + 2);
    } else if (event.code === 'Minus' || event.code === 'NumpadSubtract') {
      event.preventDefault();
      setBaseSpeed(state.baseSpeed - 2);
    } else if (event.code === 'Escape' && el.drawer.classList.contains('is-open')) {
      closeDrawer();
    }
  });

  window.addEventListener('keyup', (event) => {
    if (DRIVE_CODES.has(event.code) || SHIFT_CODES.has(event.code)) {
      if (state.pressed.delete(event.code)) {
        syncKeycaps();
        sendControlTick();
      }
      return;
    }
    if (ARROW_CODES.has(event.code)) {
      state.arrows.delete(event.code);
    }
  });

  // 失焦、切标签页、关闭页面时强制停车
  window.addEventListener('blur', () => emergencyStop());
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) emergencyStop();
  });
  window.addEventListener('beforeunload', () => {
    navigator.sendBeacon?.('/drive', 'stop');
  });

  // 屏幕机械键帽支持鼠标/触控长按
  for (const cap of el.keycaps) {
    const code = cap.dataset.key;
    const pressCap = (event) => {
      event.preventDefault();
      event.stopPropagation();
      markInteracted();
      cap.setPointerCapture?.(event.pointerId);
      state.touchPressed.add(code);
      syncKeycaps();
      sendControlTick();
    };
    const releaseCap = (event) => {
      event.stopPropagation();
      if (state.touchPressed.delete(code)) {
        syncKeycaps();
        sendControlTick();
      }
    };
    cap.addEventListener('pointerdown', pressCap);
    cap.addEventListener('pointerup', releaseCap);
    cap.addEventListener('pointercancel', releaseCap);
    cap.addEventListener('lostpointercapture', releaseCap);
  }

  // ==================== 工具栏、底栏与设置抽屉 ====================
  function openDrawer() {
    el.drawer.classList.add('is-open');
    el.drawer.setAttribute('aria-hidden', 'false');
    el.btnSettings.setAttribute('aria-expanded', 'true');
  }

  function closeDrawer() {
    el.drawer.classList.remove('is-open');
    el.drawer.setAttribute('aria-hidden', 'true');
    el.btnSettings.setAttribute('aria-expanded', 'false');
  }

  async function takeSnapshot() {
    el.shutter.classList.remove('is-flashing');
    void el.shutter.offsetWidth;
    el.shutter.classList.add('is-flashing');
    try {
      const response = await fetch(`/snapshot?t=${Date.now()}`, { cache: 'no-store' });
      if (!response.ok) throw new Error('暂无画面');
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
      link.href = url;
      link.download = `pi-rover-${stamp}.jpg`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      showToast('截图已保存');
    } catch (_err) {
      showToast('当前无可用画面，无法截图', true);
    }
  }

  el.btnLock.addEventListener('click', togglePointerLock);
  el.btnCenter.addEventListener('click', centerGimbal);
  el.btnDrawerCenter.addEventListener('click', centerGimbal);
  el.btnSnap.addEventListener('click', takeSnapshot);
  el.btnReconnect.addEventListener('click', () => {
    connectStream();
    pollStatus();
  });
  el.btnStop.addEventListener('click', () => emergencyStop('已急停'));

  el.btnSettings.addEventListener('click', () => {
    if (el.drawer.classList.contains('is-open')) closeDrawer();
    else openDrawer();
  });
  el.btnDrawerClose.addEventListener('click', closeDrawer);

  el.btnFullscreen.addEventListener('click', () => {
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => {});
    } else {
      document.documentElement.requestFullscreen?.().catch(() => {});
    }
  });

  for (const btn of el.gearButtons) {
    btn.addEventListener('click', () => setBaseSpeed(Number(btn.dataset.gear)));
  }

  el.speedSlider.addEventListener('input', () => {
    el.speedReadout.textContent = `${el.speedSlider.value}%`;
  });
  el.speedSlider.addEventListener('change', () => {
    setBaseSpeed(Number(el.speedSlider.value));
  });

  el.optSensitivity.addEventListener('input', () => {
    state.sensitivity = Number(el.optSensitivity.value);
    el.optSensitivityVal.textContent = `${state.sensitivity.toFixed(2)}°/px`;
  });

  el.optRevPan.addEventListener('change', () => {
    postJson('/api/gimbal', { reverse_pan: !el.optRevPan.checked })
      .then((res) => res.ok && res.data.gimbal && renderGimbal(res.data.gimbal))
      .catch(() => {});
  });

  el.optRevTilt.addEventListener('change', () => {
    postJson('/api/gimbal', { reverse_tilt: !el.optRevTilt.checked })
      .then((res) => res.ok && res.data.gimbal && renderGimbal(res.data.gimbal))
      .catch(() => {});
  });

  el.optHud.addEventListener('change', () => {
    el.cockpit.classList.toggle('hud-hidden', !el.optHud.checked);
  });

  el.optPan.addEventListener('input', () => {
    el.optPanVal.textContent = `${el.optPan.value}°`;
    postJson('/api/gimbal', { pan: Number(el.optPan.value) }).catch(() => {});
  });

  el.optTilt.addEventListener('input', () => {
    el.optTiltVal.textContent = `${el.optTilt.value}°`;
    postJson('/api/gimbal', { tilt: Number(el.optTilt.value) }).catch(() => {});
  });

  el.optQuality.addEventListener('input', () => {
    el.optQualityVal.textContent = el.optQuality.value;
  });
  el.optQuality.addEventListener('change', () => {
    postJson('/api/quality', { quality: Number(el.optQuality.value) })
      .then(() => showToast(`图传画质已调整为 ${el.optQuality.value}`))
      .catch(() => {});
  });

  // ==================== 启动 ====================
  buildCompassAndPitch(state.gimbal);
  connectStream();
  pollStatus();
  setInterval(pollStatus, STATUS_POLL_MS);
  setInterval(sendControlTick, CONTROL_TICK_MS);
})();
