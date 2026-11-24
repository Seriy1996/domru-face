const camBox = document.getElementById('cam');
const faceOverlay = document.getElementById('face-overlay');
let lastFrameUrl = null;
let isRenderingFrame = false;
let lastDoorLogsHash = "";

const MAX_POINTS = 60;
const CHART_INTERVAL_MS = 1000;
const chartHistory = {
    det: [],
    rec: [],
    cpu: [],
    temp: [],
    time: [],
};
let hoverIndex = -1;
let lastChartPushTs = 0;
let chartBucket = {
    detMax: 0,
    recMax: 0,
    cpuSum: 0,
    tempSum: 0,
    count: 0,
};


function escHtml(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');
}

function renderFaceBoxes(faces) {
    if (!faceOverlay) return;
    if (!faces || !faces.length) {
        faceOverlay.innerHTML = '';
        return;
    }

    faceOverlay.innerHTML = faces.map(f => {
        const [x1, y1, x2, y2] = f.box;
        const left = Math.max(0, (x1 / 640) * 100).toFixed(2);
        const top = Math.max(0, (y1 / 640) * 100).toFixed(2);
        const width = Math.min(100, ((x2 - x1) / 640) * 100).toFixed(2);
        const height = Math.min(100, ((y2 - y1) / 640) * 100).toFixed(2);
        const isKnown = f.name !== 'Неизвестный';
        const pct = Math.round((Number(f.score) || 0) * 100);
        const labelStyle = y1 < 28 ? 'bottom:auto;top:100%;margin-top:4px;margin-bottom:0;' : '';

        return `
            <div class="face-box ${isKnown ? 'known' : ''}" style="left:${left}%;top:${top}%;width:${width}%;height:${height}%;">
                <div class="face-label" style="${labelStyle}">${escHtml(f.name)} (${pct}%)</div>
            </div>
        `;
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
        const isAuto = item.mode === 'Авто';
        const badgeCls = isAuto ? 'auto' : 'manual';
        const titleColor = item.ok ? '#e6edf3' : '#f85149';
        const label = item.who
            ? `${escHtml(item.who)} → ${escHtml(item.door)}`
            : escHtml(item.door);

        return `
            <div class="door-log-item">
                <div class="door-log-left">
                    <span class="door-badge ${badgeCls}">${escHtml(item.mode)}</span>
                    <span class="door-log-title" style="color:${titleColor};">${label}</span>
                </div>
                <span class="door-log-time">${escHtml(item.time)}</span>
            </div>
        `;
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
        if (lastFrameUrl) {
            URL.revokeObjectURL(lastFrameUrl);
        }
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
    if (rawMax <= 20) return 20;
    if (rawMax <= 40) return 40;
    if (rawMax <= 60) return 60;
    if (rawMax <= 100) return 100;
    if (rawMax <= 150) return 150;
    if (rawMax <= 200) return 200;
    if (rawMax <= 300) return 300;
    return Math.ceil(rawMax / 100) * 100;
}

function pushChartPoint(detMs, recMs, cpuPct, tempC) {
    chartBucket.detMax = Math.max(chartBucket.detMax, detMs);
    chartBucket.recMax = Math.max(chartBucket.recMax, recMs);
    chartBucket.cpuSum += cpuPct;
    chartBucket.tempSum += tempC;
    chartBucket.count += 1;

    const now = Date.now();
    if (lastChartPushTs !== 0 && (now - lastChartPushTs) < CHART_INTERVAL_MS) {
        return;
    }

    lastChartPushTs = now;
    const cnt = Math.max(1, chartBucket.count);
    const nowStr = new Date().toLocaleTimeString('ru-RU', { hour12: false });

    chartHistory.det.push(chartBucket.detMax);
    chartHistory.rec.push(chartBucket.recMax);
    chartHistory.cpu.push(chartBucket.cpuSum / cnt);
    chartHistory.temp.push(chartBucket.tempSum / cnt);
    chartHistory.time.push(nowStr);

    chartBucket = { detMax: 0, recMax: 0, cpuSum: 0, tempSum: 0, count: 0 };

    if (chartHistory.det.length > MAX_POINTS) {
        chartHistory.det.shift();
        chartHistory.rec.shift();
        chartHistory.cpu.shift();
        chartHistory.temp.shift();
        chartHistory.time.shift();
        if (hoverIndex > 0) {
            hoverIndex -= 1;
        }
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

    const padLeft = 30 * dpr;
    const padRight = 28 * dpr;
    const padTop = 8 * dpr;
    const padBottom = 10 * dpr;
    const plotW = w - padLeft - padRight;
    const plotH = h - padTop - padBottom;

    const rawMaxMs = Math.max(10, ...chartHistory.det, ...chartHistory.rec);
    const niceMax = getNiceMaxMs(rawMaxMs);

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
        const leftVal = Math.round(niceMax * (1 - i / 2));
        ctx.fillText(String(leftVal), padLeft - 5 * dpr, y);

        ctx.textAlign = 'left';
        const rightVal = Math.round(100 * (1 - i / 2));
        ctx.fillText(String(rightVal), w - padRight + 5 * dpr, y);
    }

    const getX = (i) => padLeft + (plotW * i) / (MAX_POINTS - 1);
    const getY = (val, maxVal) => padTop + plotH * (1 - Math.max(0, Math.min(1, val / maxVal)));

    function drawSeries(values, maxVal, color) {
        if (values.length < 2) return;
        ctx.strokeStyle = color;
        ctx.lineWidth = 2 * dpr;
        ctx.lineJoin = 'round';
        ctx.beginPath();

        for (let i = 0; i < values.length; i++) {
            const x = getX(i);
            const y = getY(values[i], maxVal);
            if (i === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
        }
        ctx.stroke();
    }

    drawSeries(chartHistory.temp, 100, '#f85149');
    drawSeries(chartHistory.cpu, 100, '#d29922');
    drawSeries(chartHistory.rec, niceMax, '#3fb950');
    drawSeries(chartHistory.det, niceMax, '#58a6ff');

    if (hoverIndex >= 0 && hoverIndex < chartHistory.det.length) {
        const hx = getX(hoverIndex);

        ctx.save();
        ctx.strokeStyle = 'rgba(230, 237, 243, 0.35)';
        ctx.lineWidth = 1 * dpr;
        ctx.setLineDash([3 * dpr, 3 * dpr]);
        ctx.beginPath();
        ctx.moveTo(hx, padTop);
        ctx.lineTo(hx, padTop + plotH);
        ctx.stroke();
        ctx.restore();

        const points = [
            { val: chartHistory.temp[hoverIndex], max: 100, color: '#f85149' },
            { val: chartHistory.cpu[hoverIndex], max: 100, color: '#d29922' },
            { val: chartHistory.rec[hoverIndex], max: niceMax, color: '#3fb950' },
            { val: chartHistory.det[hoverIndex], max: niceMax, color: '#58a6ff' },
        ];

        for (const p of points) {
            const py = getY(p.val, p.max);
            ctx.fillStyle = p.color;
            ctx.beginPath();
            ctx.arc(hx, py, 3.5 * dpr, 0, Math.PI * 2);
            ctx.fill();
            ctx.strokeStyle = '#0d1117';
            ctx.lineWidth = 1.5 * dpr;
            ctx.stroke();
        }

        const lines = [
            { text: chartHistory.time[hoverIndex] || '', color: '#8b949e' },
            { text: `Поиск: ${chartHistory.det[hoverIndex].toFixed(1)} мс`, color: '#58a6ff' },
            { text: `Узнав.: ${chartHistory.rec[hoverIndex].toFixed(1)} мс`, color: '#3fb950' },
            { text: `CPU: ${chartHistory.cpu[hoverIndex].toFixed(0)}%`, color: '#d29922' },
            { text: `Темп.: ${chartHistory.temp[hoverIndex].toFixed(1)}°C`, color: '#f85149' },
        ];

        const fontSize = 11 * dpr;
        const lineHeight = 15 * dpr;
        const boxPadX = 8 * dpr;
        const boxPadY = 6 * dpr;
        ctx.font = `600 ${fontSize}px sans-serif`;

        let maxTextW = 0;
        for (const l of lines) {
            maxTextW = Math.max(maxTextW, ctx.measureText(l.text).width);
        }

        const boxW = maxTextW + boxPadX * 2;
        const boxH = lines.length * lineHeight + boxPadY * 2 - 3 * dpr;

        let boxX = hx + 10 * dpr;
        if (boxX + boxW > w - padRight) {
            boxX = hx - boxW - 10 * dpr;
        }
        boxX = Math.max(padLeft, boxX);
        const boxY = Math.max(padTop, (h - boxH) / 2);

        ctx.fillStyle = 'rgba(22, 27, 34, 0.94)';
        ctx.strokeStyle = '#30363d';
        ctx.lineWidth = 1 * dpr;
        drawRoundedRect(ctx, boxX, boxY, boxW, boxH, 6 * dpr);
        ctx.fill();
        ctx.stroke();

        ctx.textAlign = 'left';
        ctx.textBaseline = 'top';
        lines.forEach((l, idx) => {
            ctx.fillStyle = l.color;
            ctx.fillText(l.text, boxX + boxPadX, boxY + boxPadY + idx * lineHeight);
        });
    }
}

function updateChartHover(clientX) {
    const canvas = document.getElementById('perf-chart');
    if (!canvas || !chartHistory.det.length) return;
    const rect = canvas.getBoundingClientRect();
    const padLeft = 30;
    const padRight = 28;
    const plotW = rect.width - padLeft - padRight;
    if (plotW <= 0) return;

    const relX = clientX - rect.left - padLeft;
    const ratio = Math.max(0, Math.min(1, relX / plotW));
    const idx = Math.round(ratio * (MAX_POINTS - 1));
    const clampedIdx = Math.min(chartHistory.det.length - 1, Math.max(0, idx));

    if (clampedIdx !== hoverIndex) {
        hoverIndex = clampedIdx;
        drawPerfChart();
    }
}

function clearChartHover() {
    if (hoverIndex !== -1) {
        hoverIndex = -1;
        drawPerfChart();
    }
}

function initChartEvents() {
    const canvas = document.getElementById('perf-chart');
    if (!canvas) return;

    canvas.addEventListener('mousemove', (e) => updateChartHover(e.clientX));
    canvas.addEventListener('mouseleave', clearChartHover);
    canvas.addEventListener('touchstart', (e) => {
        if (e.touches.length) updateChartHover(e.touches[0].clientX);
    }, { passive: true });
    canvas.addEventListener('touchmove', (e) => {
        if (e.touches.length) updateChartHover(e.touches[0].clientX);
    }, { passive: true });
    canvas.addEventListener('touchend', clearChartHover);
    canvas.addEventListener('touchcancel', clearChartHover);
    window.addEventListener('blur', clearChartHover);
}

initChartEvents();

function handleCameraStatus(d) {
    if (d.door_event) {
        showDoorFeedback(d.door_event.ok, d.door_event.message);
        return;
    }
    if (d.status !== undefined) {
        const st = document.getElementById('st');
        if (st) st.innerText = d.status;
    }
    if (d.faces !== undefined) {
        renderFaceBoxes(d.faces);
    }
    if (d.door_logs !== undefined) {
        renderDoorLogs(d.door_logs);
    }
    if (d.stats) {
        const detEl = document.getElementById('m-det');
        const recEl = document.getElementById('m-rec');
        const fpsEl = document.getElementById('m-fps');
        const upEl = document.getElementById('m-uptime');
        const facesEl = document.getElementById('m-faces');

        if (detEl) detEl.innerText = `${d.stats.det_ms} мс`;
        if (recEl) recEl.innerText = `${d.stats.rec_ms} мс`;
        if (fpsEl) fpsEl.innerText = `${d.stats.fps} fps`;
        if (upEl) upEl.innerText = d.stats.stream_uptime;
        if (facesEl) facesEl.innerText = d.stats.faces_count;
    }
    if (d.system) {
        const tempEl = document.getElementById('m-temp');
        const loadEl = document.getElementById('m-load');
        if (tempEl) tempEl.innerText = d.system.temp;
        if (loadEl) loadEl.innerText = d.system.load;
    }
    if (d.stats && d.system) {
        const cpuNum = parseFloat(String(d.system.load).replace('%', '')) || 0;
        const tempNum = parseFloat(String(d.system.temp).replace('°C', '')) || 0;
        pushChartPoint(Number(d.stats.det_ms) || 0, Number(d.stats.rec_ms) || 0, cpuNum, tempNum);
    }
}

window.addEventListener('resize', drawPerfChart);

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
