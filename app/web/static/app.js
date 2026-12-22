window.latestFaceLogs = [];
let authPhone = "";
let authContracts = [];
let savedCameraId = "";
let savedDoorId = "";
let camerasLoaded = false;
let toastTimer = null;
let lastFrameUrl = null;
let isRenderingFrame = false;
let lastDoorLogsHash = "";
let lastLogsHash = "";

const phoneInput = document.getElementById('auth-phone');

function formatRuPhone(rawVal) {
    let d = rawVal.replace(/\D/g, '');
    if (!d) return '';
    if (d.startsWith('8')) d = '7' + d.slice(1);
    if (!d.startsWith('7')) d = '7' + d;
    d = d.slice(0, 11);
    let res = '+7';
    if (d.length > 1) res += ' (' + d.slice(1, 4);
    if (d.length >= 4) res += ') ';
    if (d.length > 4) res += d.slice(4, 7);
    if (d.length > 7) res += '-' + d.slice(7, 9);
    if (d.length > 9) res += '-' + d.slice(9, 11);
    return res;
}

phoneInput.addEventListener('input', (e) => {
    if (e.inputType === 'deleteContentBackward' && phoneInput.value.replace(/\D/g, '').length <= 1) {
        phoneInput.value = '';
        return;
    }
    phoneInput.value = formatRuPhone(phoneInput.value);
});
phoneInput.addEventListener('focus', () => {
    if (!phoneInput.value) phoneInput.value = '+7 (';
});
phoneInput.addEventListener('blur', () => {
    if (phoneInput.value === '+7 (' || phoneInput.value === '+7') phoneInput.value = '';
});

function openAuthModal() {
    resetAuthSteps();
    document.getElementById('auth-modal').classList.add('open');
}

function closeAuthModal() {
    document.getElementById('auth-modal').classList.remove('open');
}

function showAuthStep(n) {
    document.querySelectorAll('.auth-step').forEach(el => el.classList.remove('active'));
    document.getElementById('auth-step-' + n).classList.add('active');
}

function setAuthMsg(text, ok = true) {
    const m = document.getElementById('auth-msg');
    m.style.color = ok ? '#3fb950' : '#f85149';
    m.innerText = text;
}

function resetAuthSteps() {
    setAuthMsg("");
    showAuthStep(1);
}

async function sendAuthPhone() {
    const digits = phoneInput.value.replace(/\D/g, '');
    if (digits.length !== 11) {
        return setAuthMsg("Введите полный номер телефона (+7 ...)", false);
    }
    authPhone = digits;
    setAuthMsg("Поиск договоров...");
    const res = await fetch('/api/auth/contracts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ phone: authPhone })
    });
    const data = await res.json();
    if (!data.ok) return setAuthMsg(data.message, false);
    authContracts = data.contracts;
    document.getElementById('auth-contracts').innerHTML = authContracts.map((c, idx) =>
        `<option value="${idx}">${c.address || ('Договор ' + c.accountId)}</option>`
    ).join('');
    setAuthMsg("");
    showAuthStep(2);
}
async function requestAuthSms() {
    const idx = parseInt(document.getElementById('auth-contracts').value, 10);
    setAuthMsg("Отправка SMS...");
    const res = await fetch('/api/auth/sms', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ phone: authPhone, contract: authContracts.at(idx) })
    });
    const data = await res.json();
    if (!data.ok) return setAuthMsg(data.message, false);
    setAuthMsg("Код отправлен в SMS!");
    showAuthStep(3);
}

async function verifyAuthSms() {
    const idx = parseInt(document.getElementById('auth-contracts').value, 10);
    const code = document.getElementById('auth-sms-code').value.trim();
    if (!code) return setAuthMsg("Введите код из SMS", false);
    setAuthMsg("Проверка кода...");
    const res = await fetch('/api/auth/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ phone: authPhone, contract: authContracts.at(idx), code })
    });
    const data = await res.json();
    if (!data.ok) return setAuthMsg(data.message, false);
    closeAuthModal();
    showToast("✅ Авторизация выполнена! Загружаем камеры...", "ok");
    camerasLoaded = false;
    await loadCameras();
}

const camBox = document.getElementById('cam');
const faceOverlay = document.getElementById('face-overlay');
const MAX_POINTS = 60;
const CHART_INTERVAL_MS = 1000;
const chartHistory = { stream: [], det: [], rec: [], other: [], total: [], budget: [], cpu: [], temp: [], time: [] };
const visibleSeries = { stream: true, det: true, rec: true, other: true, total: true, cpu: true, temp: true };

try {
    const savedVis = JSON.parse(localStorage.getItem('domru_chart_series') || '{}');
    Object.keys(visibleSeries).forEach(k => {
        if (typeof savedVis[k] === 'boolean') visibleSeries[k] = savedVis[k];
    });
} catch (e) { }

function syncLegendUI() {
    document.querySelectorAll('.leg-item[data-series]').forEach(el => {
        el.classList.toggle('off', visibleSeries[el.getAttribute('data-series')] === false);
    });
}

function toggleSeries(key) {
    if (!(key in visibleSeries)) return;
    visibleSeries[key] = !visibleSeries[key];
    syncLegendUI();
    try {
        localStorage.setItem('domru_chart_series', JSON.stringify(visibleSeries));
    } catch (e) { }
    drawPerfChart();
}
syncLegendUI();

let hoverIndex = -1;
let lastChartPushTs = 0;
let chartBucket = { streamMax: 0, detMax: 0, recMax: 0, otherMax: 0, totalMax: 0, budgetLast: 250, cpuSum: 0, tempSum: 0, count: 0 };

function escHtml(str) {
    return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function renderFaceBoxes(faces) {
    if (!faceOverlay) return;
    if (!faces || !faces.length) {
        faceOverlay.innerHTML = '';
        return;
    }
    faceOverlay.innerHTML = faces.map(f => {
        const [rx1, ry1, rx2, ry2] = f.box;
        const isRel = rx2 <= 1.05 && ry2 <= 1.05;
        const x1 = isRel ? rx1 : (rx1 / 640);
        const y1 = isRel ? ry1 : (ry1 / 640);
        const x2 = isRel ? rx2 : (rx2 / 640);
        const y2 = isRel ? ry2 : (ry2 / 640);
        const left = Math.max(0, x1 * 100).toFixed(2);
        const top = Math.max(0, y1 * 100).toFixed(2);
        const width = Math.min(100, (x2 - x1) * 100).toFixed(2);
        const height = Math.min(100, (y2 - y1) * 100).toFixed(2);
        const isKnown = f.name !== 'Неизвестный';
        const pct = Math.round((Number(f.score) || 0) * 100);
        const labelStyle = y1 < 0.05 ? 'bottom:auto;top:100%;margin-top:4px;margin-bottom:0;' : '';
        return `<div class="face-box ${isKnown ? 'known' : ''}" style="left:${left}%;top:${top}%;width:${width}%;height:${height}%;"><div class="face-label" style="${labelStyle}">${escHtml(f.name)} (${pct}%)</div></div>`;
    }).join('');
}
function renderDoorLogs(logs) {
    const box = document.getElementById('door-logs');
    if (!box) return;
    const hash = JSON.stringify(logs);
    if (hash === lastDoorLogsHash) return;
    lastDoorLogsHash = hash;
    const items = logs.slice(0, 5);
    if (!items.length) {
        box.innerHTML = '<div style="color:#8b949e;font-size:14px;">Открытий пока не было</div>';
        return;
    }
    box.innerHTML = items.map(item => {
        const badgeCls = item.mode === 'Авто' ? 'auto' : 'manual';
        const label = item.who ? `${escHtml(item.who)} → ${escHtml(item.door)}` : escHtml(item.door);
        return `<div class="door-log-item"><div class="door-log-left"><span class="door-badge ${badgeCls}">${escHtml(item.mode)}</span><span class="door-log-title" style="color:${item.ok ? '#e6edf3' : '#f85149'};">${label}</span></div><span class="door-log-time">${escHtml(item.time)}</span></div>`;
    }).join('');
}

async function renderFrameBlob(blob) {
    if (isRenderingFrame) return;
    isRenderingFrame = true;
    const url = URL.createObjectURL(blob);
    const img = new Image();
    img.src = url;
    try {
        await img.decode();
        if (camBox) camBox.style.backgroundImage = `url('${url}')`;
        if (lastFrameUrl) URL.revokeObjectURL(lastFrameUrl);
        lastFrameUrl = url;
    } catch (e) {
        URL.revokeObjectURL(url);
    } finally {
        isRenderingFrame = false;
    }
}

function showDoorFeedback(ok, message) {
    const btn = document.getElementById('btn-door');
    if (!btn) return;
    btn.disabled = true;
    btn.classList.remove('open');
    if (ok) {
        btn.classList.add('open');
        btn.innerText = `✅ ${message}`;
    } else {
        btn.innerText = `❌ ${message}`;
    }
    setTimeout(() => {
        btn.classList.remove('open');
        btn.innerText = '🔓 Открыть дверь';
        btn.disabled = false;
    }, 3000);
}

function getNiceMaxMs(rawMax) {
    const steps = new Array(10, 20, 40, 60, 100, 150, 200, 300, 500);
    for (const s of steps) {
        if (rawMax <= s) return s;
    }
    return Math.ceil(rawMax / 200) * 200;
}

function pushChartPoint(streamMs, detMs, recMs, otherMs, totalMs, budgetMs, cpuPct, tempC) {
    chartBucket.streamMax = Math.max(chartBucket.streamMax, streamMs);
    chartBucket.detMax = Math.max(chartBucket.detMax, detMs);
    chartBucket.recMax = Math.max(chartBucket.recMax, recMs);
    chartBucket.otherMax = Math.max(chartBucket.otherMax, otherMs);
    chartBucket.totalMax = Math.max(chartBucket.totalMax, totalMs);
    chartBucket.budgetLast = budgetMs > 0 ? budgetMs : 250;
    chartBucket.cpuSum += cpuPct;
    chartBucket.tempSum += tempC;
    chartBucket.count += 1;

    const now = Date.now();
    if (lastChartPushTs !== 0 && (now - lastChartPushTs) < CHART_INTERVAL_MS) return;
    lastChartPushTs = now;

    const cnt = Math.max(1, chartBucket.count);
    chartHistory.stream.push(chartBucket.streamMax);
    chartHistory.det.push(chartBucket.detMax);
    chartHistory.rec.push(chartBucket.recMax);
    chartHistory.other.push(chartBucket.otherMax);
    chartHistory.total.push(chartBucket.totalMax);
    chartHistory.budget.push(chartBucket.budgetLast);
    chartHistory.cpu.push(chartBucket.cpuSum / cnt);
    chartHistory.temp.push(chartBucket.tempSum / cnt);
    chartHistory.time.push(new Date().toLocaleTimeString('ru-RU', { hour12: false }));

    chartBucket = { streamMax: 0, detMax: 0, recMax: 0, otherMax: 0, totalMax: 0, budgetLast: chartBucket.budgetLast, cpuSum: 0, tempSum: 0, count: 0 };
    if (chartHistory.det.length > MAX_POINTS) {
        Object.values(chartHistory).forEach(arr => arr.shift());
        if (hoverIndex > 0) hoverIndex -= 1;
    }
    drawPerfChart();
}
function drawRoundedRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + w - r, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h - r);
    ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    ctx.lineTo(x + r, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - r);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
}

function getChartPaddings(niceMax) {
    const showRightAxis = (visibleSeries.cpu || visibleSeries.temp) && niceMax !== 100;
    return { showRightAxis, padLeft: 44, padRight: showRightAxis ? 44 : 10 };
}

function getCurrentNiceMax() {
    const curBudget = chartHistory.budget.length ? chartHistory.budget.at(-1) : 250;
    const activeMs = new Array(1).fill(10);
    if (visibleSeries.stream) activeMs.push(...chartHistory.stream);
    if (visibleSeries.det) activeMs.push(...chartHistory.det);
    if (visibleSeries.rec) activeMs.push(...chartHistory.rec);
    if (visibleSeries.other) activeMs.push(...chartHistory.other);
    if (visibleSeries.total) activeMs.push(...chartHistory.total, curBudget);
    return { niceMax: getNiceMaxMs(Math.max(...activeMs)), curBudget };
}

function drawPerfChart() {
    const canvas = document.getElementById('perf-chart');
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    if (rect.width <= 0) return;

    const dpr = window.devicePixelRatio || 1;
    const w = Math.round(rect.width * dpr);
    const h = Math.round(rect.height * dpr);
    if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
    }

    const ctx = canvas.getContext('2d');
    ctx.clearRect(0, 0, w, h);

    const { niceMax, curBudget } = getCurrentNiceMax();
    const pads = getChartPaddings(niceMax);
    const padLeft = pads.padLeft * dpr;
    const padRight = pads.padRight * dpr;
    const padTop = 8 * dpr;
    const padBottom = 10 * dpr;
    const plotW = w - padLeft - padRight;
    const plotH = h - padTop - padBottom;

    ctx.strokeStyle = '#21262d';
    ctx.lineWidth = 1 * dpr;
    ctx.fillStyle = '#8b949e';
    ctx.font = `${10 * dpr}px sans-serif`;
    ctx.textBaseline = 'middle';

    for (let i = 0; i <= 2; i++) {
        const y = padTop + (plotH * i) / 2;
        ctx.beginPath();
        ctx.moveTo(padLeft, y);
        ctx.lineTo(w - padRight, y);
        ctx.stroke();

        ctx.textAlign = 'right';
        const leftNum = Math.round(niceMax * (1 - i / 2));
        ctx.fillText(i === 0 ? `${leftNum} мс` : String(leftNum), padLeft - 5 * dpr, y);

        if (pads.showRightAxis) {
            ctx.textAlign = 'left';
            const rightNum = Math.round(100 * (1 - i / 2));
            ctx.fillText(i === 0 ? `${rightNum}%/°` : String(rightNum), w - padRight + 5 * dpr, y);
        }
    }

    const getX = (i) => padLeft + (plotW * i) / (MAX_POINTS - 1);
    const getY = (val, maxVal) => padTop + plotH * (1 - Math.max(0, Math.min(1, val / maxVal)));

    if (visibleSeries.total) {
        const budgetY = getY(curBudget, niceMax);
        ctx.save();
        ctx.strokeStyle = 'rgba(248,81,73,0.45)';
        ctx.lineWidth = 1 * dpr;
        ctx.setLineDash([4 * dpr, 4 * dpr]);
        ctx.beginPath();
        ctx.moveTo(padLeft, budgetY);
        ctx.lineTo(w - padRight, budgetY);
        ctx.stroke();
        ctx.restore();
    }

    function drawSeries(values, maxVal, color, lw = 2) {
        if (values.length < 2) return;
        ctx.strokeStyle = color;
        ctx.lineWidth = lw * dpr;
        ctx.lineJoin = 'round';
        ctx.beginPath();
        for (let i = 0; i < values.length; i++) {
            const x = getX(i);
            const y = getY(values.at(i), maxVal);
            if (i === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
        }
        ctx.stroke();
    }

    if (visibleSeries.temp) drawSeries(chartHistory.temp, 100, '#f85149');
    if (visibleSeries.cpu) drawSeries(chartHistory.cpu, 100, '#d29922');
    if (visibleSeries.total) drawSeries(chartHistory.total, niceMax, 'rgba(230,237,243,0.7)', 1.5);
    if (visibleSeries.other) drawSeries(chartHistory.other, niceMax, '#39c5cf');
    if (visibleSeries.stream) drawSeries(chartHistory.stream, niceMax, '#a371f7');
    if (visibleSeries.rec) drawSeries(chartHistory.rec, niceMax, '#3fb950');
    if (visibleSeries.det) drawSeries(chartHistory.det, niceMax, '#58a6ff');
    if (hoverIndex >= 0 && hoverIndex < chartHistory.det.length) {
        const hx = getX(hoverIndex);
        ctx.save();
        ctx.strokeStyle = 'rgba(230,237,243,0.35)';
        ctx.lineWidth = 1 * dpr;
        ctx.setLineDash([3 * dpr, 3 * dpr]);
        ctx.beginPath();
        ctx.moveTo(hx, padTop);
        ctx.lineTo(hx, padTop + plotH);
        ctx.stroke();
        ctx.restore();

        const tot = chartHistory.total.at(hoverIndex) || 0;
        const bud = chartHistory.budget.at(hoverIndex) || 250;
        const pctB = bud > 0 ? Math.round((tot / bud) * 100) : 0;
        const lines = [{ text: chartHistory.time.at(hoverIndex) || '', color: '#8b949e' }];
        if (visibleSeries.stream) lines.push({ text: `Поток: ${chartHistory.stream.at(hoverIndex).toFixed(1)} мс`, color: '#a371f7' });
        if (visibleSeries.det) lines.push({ text: `Поиск: ${chartHistory.det.at(hoverIndex).toFixed(1)} мс`, color: '#58a6ff' });
        if (visibleSeries.rec) lines.push({ text: `Узнав.: ${chartHistory.rec.at(hoverIndex).toFixed(1)} мс`, color: '#3fb950' });
        if (visibleSeries.other) lines.push({ text: `Прочее: ${chartHistory.other.at(hoverIndex).toFixed(1)} мс`, color: '#39c5cf' });
        if (visibleSeries.total) {
            const bCol = pctB > 90 ? '#f85149' : (pctB > 70 ? '#d29922' : '#79c0ff');
            lines.push({ text: `Всего: ${tot.toFixed(0)}/${bud.toFixed(0)} мс (${pctB}%)`, color: bCol });
        }
        if (visibleSeries.cpu || visibleSeries.temp) {
            const p = [];
            if (visibleSeries.cpu) p.push(`CPU: ${chartHistory.cpu.at(hoverIndex).toFixed(0)}%`);
            if (visibleSeries.temp) p.push(`${chartHistory.temp.at(hoverIndex).toFixed(1)}°C`);
            lines.push({ text: p.join(' • '), color: visibleSeries.cpu ? '#d29922' : '#f85149' });
        }

        ctx.font = `600 ${11 * dpr}px sans-serif`;
        let maxTextW = 0;
        for (const l of lines) maxTextW = Math.max(maxTextW, ctx.measureText(l.text).width);
        const boxW = maxTextW + 16 * dpr;
        const boxH = lines.length * 14.5 * dpr + 9 * dpr;
        let boxX = hx + 10 * dpr;
        if (boxX + boxW > w - padRight) boxX = hx - boxW - 10 * dpr;
        boxX = Math.max(padLeft, boxX);
        const boxY = Math.max(padTop, (h - boxH) / 2);

        ctx.fillStyle = 'rgba(22,27,34,0.94)';
        ctx.strokeStyle = '#30363d';
        ctx.lineWidth = 1 * dpr;
        drawRoundedRect(ctx, boxX, boxY, boxW, boxH, 6 * dpr);
        ctx.fill();
        ctx.stroke();

        ctx.textAlign = 'left';
        ctx.textBaseline = 'top';
        lines.forEach((l, idx) => {
            ctx.fillStyle = l.color;
            ctx.fillText(l.text, boxX + 8 * dpr, boxY + 6 * dpr + idx * 14.5 * dpr);
        });
    }
}

function updateChartHover(clientX) {
    const canvas = document.getElementById('perf-chart');
    if (!canvas || !chartHistory.det.length) return;
    const rect = canvas.getBoundingClientRect();
    const { niceMax } = getCurrentNiceMax();
    const { padLeft, padRight } = getChartPaddings(niceMax);
    const plotW = rect.width - padLeft - padRight;
    if (plotW <= 0) return;
    const ratio = Math.max(0, Math.min(1, (clientX - rect.left - padLeft) / plotW));
    const idx = Math.min(chartHistory.det.length - 1, Math.max(0, Math.round(ratio * (MAX_POINTS - 1))));
    if (idx !== hoverIndex) {
        hoverIndex = idx;
        drawPerfChart();
    }
}

function clearChartHover() {
    if (hoverIndex !== -1) {
        hoverIndex = -1;
        drawPerfChart();
    }
}

const perfCanvas = document.getElementById('perf-chart');
if (perfCanvas) {
    perfCanvas.addEventListener('mousemove', e => updateChartHover(e.clientX));
    perfCanvas.addEventListener('mouseleave', clearChartHover);
    perfCanvas.addEventListener('touchstart', e => {
        const t = e.touches.item(0);
        if (t) updateChartHover(t.clientX);
    }, { passive: true });
    perfCanvas.addEventListener('touchmove', e => {
        const t = e.touches.item(0);
        if (t) updateChartHover(t.clientX);
    }, { passive: true });
    perfCanvas.addEventListener('touchend', clearChartHover);
}
window.addEventListener('resize', drawPerfChart);
function handleCameraStatus(d) {
    if (d.door_event) {
        showDoorFeedback(d.door_event.ok, d.door_event.message);
        return;
    }
    if (d.status !== undefined) document.getElementById('st').innerText = d.status;
    if (d.faces !== undefined) renderFaceBoxes(d.faces);
    if (d.door_logs !== undefined) renderDoorLogs(d.door_logs);
    if (d.stats) {
        const sMs = Number(d.stats.stream_ms) || 0;
        const dMs = Number(d.stats.det_ms) || 0;
        const rMs = Number(d.stats.rec_ms) || 0;
        const tMs = Number(d.stats.total_ms) || 0;
        const bMs = Number(d.stats.budget_ms) || 250;
        const oMs = Math.max(0, tMs - dMs - rMs);
        document.getElementById('m-stream').innerText = `${sMs.toFixed(1)} мс`;
        document.getElementById('m-det').innerText = `${dMs.toFixed(1)} мс`;
        document.getElementById('m-rec').innerText = `${rMs.toFixed(1)} мс`;
        document.getElementById('m-other').innerText = `${oMs.toFixed(1)} мс`;
        const totEl = document.getElementById('m-total');
        totEl.innerText = `${Math.round(tMs)}/${Math.round(bMs)} мс`;
        const r = bMs > 0 ? (tMs / bMs) : 0;
        totEl.style.color = r > 0.9 ? '#f85149' : (r > 0.7 ? '#d29922' : '#e6edf3');
        document.getElementById('m-fps').innerText = `${d.stats.fps} fps`;
        document.getElementById('m-uptime').innerText = d.stats.stream_uptime;
        document.getElementById('m-faces').innerText = d.stats.faces_count;
    }
    if (d.system) {
        document.getElementById('m-temp').innerText = d.system.temp;
        document.getElementById('m-load').innerText = d.system.load;
    }
    if (d.stats && d.system) {
        const sMs = Number(d.stats.stream_ms) || 0;
        const dMs = Number(d.stats.det_ms) || 0;
        const rMs = Number(d.stats.rec_ms) || 0;
        const tMs = Number(d.stats.total_ms) || 0;
        const bMs = Number(d.stats.budget_ms) || 250;
        const cpuNum = parseFloat(String(d.system.load).replace('%', '')) || 0;
        const tempNum = parseFloat(String(d.system.temp).replace('°C', '')) || 0;
        pushChartPoint(sMs, dMs, rMs, Math.max(0, tMs - dMs - rMs), tMs, bMs, cpuNum, tempNum);
    }
}

async function openDoor() {
    const btn = document.getElementById('btn-door');
    if (!btn || btn.disabled) return;
    btn.disabled = true;
    btn.classList.remove('open');
    btn.innerText = '⏳ Открываем...';
    try {
        const res = await fetch('/api/door/open', { method: 'POST' });
        const data = await res.json();
        showDoorFeedback(data.ok, data.message);
    } catch (e) {
        showDoorFeedback(false, 'Ошибка сети');
    }
}

function handleBaseLogs(logs, force = false) {
    const list = Array.isArray(logs) ? logs : [];
    const hash = JSON.stringify(list);
    if (!force && hash === lastLogsHash) return;
    lastLogsHash = hash;
    const logBox = document.getElementById('logs');
    logBox.className = 'logs-grid';
    const items = list.slice(0, 6);
    if (!items.length) {
        logBox.innerHTML = '<div class="logs-empty">Пока никто не зафиксирован</div>';
        return;
    }
    logBox.innerHTML = items.map(l => {
        const col = l.name !== 'Неизвестный' ? '#3fb950' : '#f85149';
        return `<div class="log-card"><img class="thumb-img" src="/thumb/${l.id}.jpg" alt="face"><div class="log-body"><div class="log-name" style="color:${col};">${l.name}</div><div class="log-meta">${l.time} • ${(l.score * 100).toFixed(0)}%</div><button class="btn-add" onclick="saveFromHistory('${l.id}')">➕ В базу</button></div></div>`;
    }).join('');
}

async function saveFromHistory(captureId) {
    const name = prompt("Введите имя для этого человека (например: vladimir):");
    if (!name || !name.trim()) return;
    const res = await fetch('/save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: name.trim(), capture_id: captureId })
    });
    const data = await res.json();
    showToast(data.ok ? `✅ ${data.message}` : `❌ ${data.message}`, data.ok ? 'ok' : 'err');
    if (data.ok) loadList();
}

async function loadList() {
    const box = document.getElementById('list');
    box.className = 'logs-grid';
    try {
        const files = await (await fetch('/faces')).json();
        if (!files.length) {
            box.innerHTML = '<div class="logs-empty">Пока нет сохранённых фото</div>';
            return;
        }
        box.innerHTML = files.map(f => {
            const base = f.replace(/\.[^.]+$/, '');
            const parts = base.split('_');
            const personName = parts.length > 1 ? parts.slice(0, -1).join('_') : base;
            return `<div class="log-card"><img class="thumb-img" src="/known/${encodeURIComponent(f)}" alt="${personName}"><div class="log-body"><div class="log-name" style="color:#3fb950;">${personName}</div><div class="log-meta" title="${f}">${f}</div><button class="btn-del" onclick="delFace('${f}')">🗑 Удалить</button></div></div>`;
        }).join('');
    } catch (e) {
        box.innerHTML = '<div class="logs-empty">Ошибка загрузки списка</div>';
    }
}

async function delFace(file) {
    if (!confirm('Удалить ' + file + '?')) return;
    await fetch('/delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ file })
    });
    loadList();
}
function toggleAcc(headerEl) {
    const card = headerEl.closest('.acc-card');
    const wasOpen = card.classList.contains('open');
    document.querySelectorAll('#tab-settings .acc-card.open').forEach(el => el.classList.remove('open'));
    if (!wasOpen) card.classList.add('open');
}

function showToast(text, type = "info") {
    const el = document.getElementById('toast');
    el.innerText = text;
    el.className = `toast show ${type}`;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('show'), 3500);
}

function syncFpsSliders(changed) {
    const idleEl = document.getElementById('cfg-idle-fps');
    const activeEl = document.getElementById('cfg-fps');
    let iVal = parseInt(idleEl.value, 10) || 1;
    let aVal = parseInt(activeEl.value, 10) || 4;
    if (changed === 'idle' && iVal > aVal) {
        aVal = iVal;
        activeEl.value = aVal;
    } else if (changed === 'active' && aVal < iVal) {
        iVal = aVal;
        idleEl.value = iVal;
    }
    document.getElementById('v-idle-fps').innerText = iVal;
    document.getElementById('v-fps').innerText = aVal;
}

function toggleStreamSource() {
    const isDomru = document.getElementById('cfg-source').value === 'domru';
    document.getElementById('domru-fields').style.display = isDomru ? 'flex' : 'none';
    document.getElementById('url-fields').style.display = isDomru ? 'none' : 'flex';
    if (isDomru && !camerasLoaded) loadCameras();
}

function toggleAutoOpen() {
    document.getElementById('auto-fields').style.display = document.getElementById('cfg-auto').checked ? 'flex' : 'none';
}

function toggleMqttFields() {
    document.getElementById('mqtt-fields').style.display = document.getElementById('cfg-mqtt').checked ? 'flex' : 'none';
}

async function testMqtt(kind) {
    showToast('⏳ Отправка тестового сигнала...', 'info');
    try {
        const res = await fetch('/api/mqtt/test', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ kind })
        });
        const data = await res.json();
        showToast(data.ok ? `✅ ${data.message}` : `❌ ${data.message}`, data.ok ? 'ok' : 'err');
    } catch (e) {
        showToast('❌ Ошибка сети при тесте MQTT', 'err');
    }
}

async function loadCameras() {
    if (document.getElementById('cfg-source').value !== 'domru') return;
    const sel = document.getElementById('cfg-cam');
    const doorSel = document.getElementById('cfg-door');
    sel.innerHTML = `<option value="${savedCameraId}">Обновление списка...</option>`;
    try {
        const data = await (await fetch('/api/cameras')).json();
        const list = data.cameras || [];
        const doors = data.doors || [];
        if (!list.length) {
            sel.innerHTML = `<option value="${savedCameraId}">Камера ID: ${savedCameraId}</option>`;
        } else {
            sel.innerHTML = list.map(c => `<option value="${c.id}">${c.name} (${c.id})</option>`).join('');
            if (savedCameraId && !list.some(c => c.id === savedCameraId)) {
                sel.innerHTML += `<option value="${savedCameraId}">Текущая (${savedCameraId})</option>`;
            }
            if (savedCameraId) sel.value = savedCameraId;
            if (savedCameraId && probedWidth === 0) {
                probeStreamResolution();
            }
        }
        if (!doors.length) {
            doorSel.innerHTML = savedDoorId
                ? `<option value="${savedDoorId}">Замок (${savedDoorId})</option>`
                : '<option value="">Нет доступных замков</option>';
        } else {
            doorSel.innerHTML = doors.map(d => `<option value="${d.id}">${d.name}</option>`).join('');
            if (savedDoorId && doors.some(d => d.id === savedDoorId)) doorSel.value = savedDoorId;
        }
        camerasLoaded = true;
    } catch (e) {
        sel.innerHTML = `<option value="${savedCameraId}">Камера ID: ${savedCameraId}</option>`;
    }
}

async function loadSettings() {
    const c = await (await fetch('/settings')).json();
    const source = c.stream_source || "domru";
    savedCameraId = String(c.camera_id || "");
    savedDoorId = String(c.door_id || "");
    probedWidth = Number(c.stream_width) || 0;
    probedHeight = Number(c.stream_height) || 0;
    updateStreamResUI(probedWidth, probedHeight);

    document.getElementById('cfg-source').value = source;
    document.getElementById('cfg-url').value = c.stream_url || "";
    toggleStreamSource();
    document.getElementById('btn-door').style.display = (source === 'domru') ? 'block' : 'none';
    document.getElementById('cfg-auto').checked = Boolean(c.auto_open);
    document.getElementById('cfg-cd').value = c.auto_open_cooldown ?? 15;
    document.getElementById('v-cd').innerText = c.auto_open_cooldown ?? 15;
    toggleAutoOpen();
    document.getElementById('cfg-minface').value = c.min_face_px ?? 60;
    document.getElementById('v-minface').innerText = c.min_face_px ?? 60;
    document.getElementById('cfg-sharp').value = c.min_sharpness ?? 35;
    document.getElementById('v-sharp').innerText = c.min_sharpness ?? 35;
    document.getElementById('cfg-det').value = c.det_threshold ?? 0.50;
    document.getElementById('v-det').innerText = c.det_threshold ?? 0.50;
    document.getElementById('cfg-sim').value = c.similarity_threshold;
    document.getElementById('v-sim').innerText = c.similarity_threshold;
    document.getElementById('cfg-crop').value = c.crop_x;
    document.getElementById('v-crop').innerText = c.crop_x;
    document.getElementById('cfg-idle-fps').value = c.idle_fps ?? 1;
    document.getElementById('v-idle-fps').innerText = c.idle_fps ?? 1;
    document.getElementById('cfg-fps').value = c.fps ?? 4;
    document.getElementById('v-fps').innerText = c.fps ?? 4;
    document.getElementById('cfg-ls').value = c.light_stream ? "1" : "0";
    document.getElementById('cfg-mqtt').checked = Boolean(c.mqtt_enabled);
    document.getElementById('cfg-mqtt-host').value = c.mqtt_host || "mqtt.dealgate.ru";
    document.getElementById('cfg-mqtt-port').value = c.mqtt_port ?? 1883;
    document.getElementById('cfg-mqtt-user').value = c.mqtt_user || "";
    document.getElementById('cfg-mqtt-pass').value = c.mqtt_pass || "";
    document.getElementById('cfg-mqtt-cid').value = c.mqtt_client_id || "intercom-domru";
    document.getElementById('cfg-mqtt-power').value = c.mqtt_topic_power || "intercom-domru/power";
    document.getElementById('cfg-mqtt-open').value = c.mqtt_topic_open || "intercom-domru/open";
    document.getElementById('cfg-mqtt-motion').value = c.mqtt_topic_motion || "intercom-domru/motion";
    toggleMqttFields();
    if (source === 'domru' && c.authenticated === false) openAuthModal();
}

async function saveSettings() {
    const source = document.getElementById('cfg-source').value;
    const customUrl = document.getElementById('cfg-url').value.trim();
    if (source === 'url' && !customUrl) {
        showToast('❌ Укажите ссылку на видеопоток!', 'err');
        return;
    }
    showToast('⏳ Сохранение настроек...', 'info');
    savedCameraId = document.getElementById('cfg-cam').value.trim();
    savedDoorId = document.getElementById('cfg-door').value.trim();
    const payload = {
        stream_source: source,
        stream_url: customUrl,
        auto_open: document.getElementById('cfg-auto').checked,
        auto_open_cooldown: parseInt(document.getElementById('cfg-cd').value, 10),
        min_face_px: parseInt(document.getElementById('cfg-minface').value, 10),
        min_sharpness: parseInt(document.getElementById('cfg-sharp').value, 10),
        det_threshold: parseFloat(document.getElementById('cfg-det').value),
        similarity_threshold: parseFloat(document.getElementById('cfg-sim').value),
        crop_x: parseInt(document.getElementById('cfg-crop').value, 10),
        idle_fps: parseInt(document.getElementById('cfg-idle-fps').value, 10),
        fps: parseInt(document.getElementById('cfg-fps').value, 10),
        light_stream: document.getElementById('cfg-ls').value === "1",
        camera_id: savedCameraId,
        door_id: savedDoorId,
        mqtt_enabled: document.getElementById('cfg-mqtt').checked,
        mqtt_host: document.getElementById('cfg-mqtt-host').value.trim(),
        mqtt_port: parseInt(document.getElementById('cfg-mqtt-port').value, 10) || 1883,
        mqtt_user: document.getElementById('cfg-mqtt-user').value.trim(),
        mqtt_pass: document.getElementById('cfg-mqtt-pass').value,
        mqtt_client_id: document.getElementById('cfg-mqtt-cid').value.trim(),
        mqtt_topic_power: document.getElementById('cfg-mqtt-power').value.trim(),
        mqtt_topic_open: document.getElementById('cfg-mqtt-open').value.trim(),
        mqtt_topic_motion: document.getElementById('cfg-mqtt-motion').value.trim(),
        stream_width: probedWidth,
        stream_height: probedHeight,
    };
    const res = await fetch('/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    });
    const data = await res.json();
    showToast(data.ok ? `✅ ${data.message}` : `❌ ${data.message}`, data.ok ? 'ok' : 'err');
    if (data.ok) {
        document.getElementById('btn-door').style.display = (source === 'domru') ? 'block' : 'none';
        setTimeout(() => switchTab('main'), 800);
    }
}

function switchTab(tabName) {
    document.querySelectorAll('.tab-pane').forEach(el => el.classList.remove('active'));
    document.querySelectorAll('.tab-btn').forEach(el => el.classList.remove('active'));
    document.getElementById('tab-' + tabName)?.classList.add('active');
    document.getElementById('btn-tab-' + tabName)?.classList.add('active');
    if (tabName === 'base') {
        handleBaseLogs(window.latestFaceLogs, true);
        loadList();
    }
}

function connectWS() {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${location.host}/ws`);
    ws.binaryType = 'blob';
    ws.onmessage = (ev) => {
        if (typeof ev.data === 'string') {
            try {
                const d = JSON.parse(ev.data);
                handleCameraStatus(d);
                if (Array.isArray(d.logs)) {
                    window.latestFaceLogs = d.logs;
                    handleBaseLogs(d.logs, false);
                }
            } catch (e) { }
        } else {
            renderFrameBlob(ev.data);
        }
    };
    ws.onclose = () => setTimeout(connectWS, 1500);
    ws.onerror = () => ws.close();
}

let probedWidth = 0;
let probedHeight = 0;

function updateStreamResUI(w, h, statusMsg = "") {
    const el = document.getElementById('stream-res-text');
    if (!el) return;
    if (statusMsg) {
        el.style.color = '#79c0ff';
        el.innerText = statusMsg;
        return;
    }
    if (w > 0 && h > 0) {
        const side = Math.min(528, w, h);
        el.style.color = '#3fb950';
        el.innerText = `Разрешение: ${w}×${h} (анализ: ${side}×${side})`;
    } else {
        el.style.color = '#8b949e';
        el.innerText = 'Разрешение: не определено';
    }
}

async function probeStreamResolution() {
    const source = document.getElementById('cfg-source').value;
    const camId = document.getElementById('cfg-cam').value.trim();
    const customUrl = document.getElementById('cfg-url').value.trim();
    const lightStream = document.getElementById('cfg-ls').value === "1";

    if (source === 'domru' && !camId) return;
    if (source === 'url' && !customUrl) {
        probedWidth = 0;
        probedHeight = 0;
        updateStreamResUI(0, 0);
        return;
    }

    updateStreamResUI(0, 0, '⏳ Проверка разрешения потока...');
    try {
        const res = await fetch('/api/stream/probe', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                stream_source: source,
                camera_id: camId,
                stream_url: customUrl,
                light_stream: lightStream
            })
        });
        const data = await res.json();
        if (data.ok) {
            probedWidth = data.width;
            probedHeight = data.height;
            updateStreamResUI(probedWidth, probedHeight);
        } else {
            probedWidth = 0;
            probedHeight = 0;
            const el = document.getElementById('stream-res-text');
            if (el) {
                el.style.color = '#f85149';
                el.innerText = `❌ ${data.message}`;
            }
        }
    } catch (e) {
        updateStreamResUI(0, 0, '❌ Ошибка сети при проверке');
    }
}


loadSettings();
loadList();
connectWS();