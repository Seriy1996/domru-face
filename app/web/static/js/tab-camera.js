import { $, escHtml, postJson, setText } from './utils.js';
import { pushChartPoint } from './chart.js';

let lastFrameUrl = null;
let isRenderingFrame = false;
let lastDoorLogsHash = '';

function renderFaceBoxes(faces) {
    const faceOverlay = $('face-overlay');
    if (!faceOverlay) return;
    if (!faces?.length) {
        faceOverlay.innerHTML = '';
        return;
    }
    faceOverlay.innerHTML = faces.map((f) => {
        const [rx1, ry1, rx2, ry2] = f.box;
        const isRel = rx2 <= 1.05 && ry2 <= 1.05;
        const [x1, y1, x2, y2] = isRel ? [rx1, ry1, rx2, ry2] : [rx1 / 640, ry1 / 640, rx2 / 640, ry2 / 640];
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
    const box = $('door-logs');
    if (!box) return;
    const hash = JSON.stringify(logs);
    if (hash === lastDoorLogsHash) return;
    lastDoorLogsHash = hash;

    const items = logs.slice(0, 5);
    if (!items.length) {
        box.innerHTML = '<div style="color:#8b949e;font-size:14px;">Открытий пока не было</div>';
        return;
    }
    box.innerHTML = items.map((item) => {
        const badgeCls = item.mode === 'Авто' ? 'auto' : 'manual';
        const label = item.who ? `${escHtml(item.who)} → ${escHtml(item.door)}` : escHtml(item.door);
        return `<div class="door-log-item"><div class="door-log-left"><span class="door-badge ${badgeCls}">${escHtml(item.mode)}</span><span class="door-log-title" style="color:${item.ok ? '#e6edf3' : '#f85149'};">${label}</span></div><span class="door-log-time">${escHtml(item.time)}</span></div>`;
    }).join('');
}

export async function renderFrameBlob(blob) {
    if (isRenderingFrame) return;
    isRenderingFrame = true;
    const url = URL.createObjectURL(blob);
    const img = new Image();
    img.src = url;
    try {
        await img.decode();
        const camBox = $('cam');
        if (camBox) camBox.style.backgroundImage = `url('${url}')`;
        if (lastFrameUrl) URL.revokeObjectURL(lastFrameUrl);
        lastFrameUrl = url;
    } catch {
        URL.revokeObjectURL(url);
    } finally {
        isRenderingFrame = false;
    }
}

function showDoorFeedback(ok, message) {
    const btn = $('btn-door');
    if (!btn) return;
    btn.disabled = true;
    btn.classList.remove('open');
    btn.classList.toggle('open', Boolean(ok));
    btn.innerText = `${ok ? '✅' : '❌'} ${message}`;
    setTimeout(() => {
        btn.classList.remove('open');
        btn.innerText = '🔓 Открыть дверь';
        btn.disabled = false;
    }, 3000);
}

export function handleCameraStatus(d) {
    if (d.door_event) return showDoorFeedback(d.door_event.ok, d.door_event.message);
    if (d.status !== undefined) setText('st', d.status);
    if (d.faces !== undefined) renderFaceBoxes(d.faces);
    if (d.door_logs !== undefined) renderDoorLogs(d.door_logs);

    if (d.stats) {
        const sMs = Number(d.stats.stream_ms) || 0;
        const dMs = Number(d.stats.det_ms) || 0;
        const rMs = Number(d.stats.rec_ms) || 0;
        const tMs = Number(d.stats.total_ms) || 0;
        const bMs = Number(d.stats.budget_ms) || 250;
        const oMs = Math.max(0, tMs - dMs - rMs);

        setText('m-stream', `${sMs.toFixed(1)} мс`);
        setText('m-det', `${dMs.toFixed(1)} мс`);
        setText('m-rec', `${rMs.toFixed(1)} мс`);
        setText('m-other', `${oMs.toFixed(1)} мс`);
        setText('m-fps', `${d.stats.fps} fps`);
        setText('m-uptime', d.stats.stream_uptime);
        setText('m-faces', d.stats.faces_count);

        const totEl = $('m-total');
        if (totEl) {
            totEl.innerText = `${Math.round(tMs)}/${Math.round(bMs)} мс`;
            const ratio = bMs > 0 ? tMs / bMs : 0;
            totEl.style.color = ratio > 0.9 ? '#f85149' : (ratio > 0.7 ? '#d29922' : '#e6edf3');
        }
    }

    if (d.system) {
        setText('m-temp', d.system.temp);
        setText('m-load', d.system.load);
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

export async function openDoor() {
    const btn = $('btn-door');
    if (!btn || btn.disabled) return;
    btn.disabled = true;
    btn.classList.remove('open');
    btn.innerText = '⏳ Открываем...';
    try {
        const data = await postJson('/api/door/open');
        showDoorFeedback(data.ok, data.message);
    } catch {
        showDoorFeedback(false, 'Ошибка сети');
    }
}
