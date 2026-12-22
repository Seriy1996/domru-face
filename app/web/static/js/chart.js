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

let hoverIndex = -1;
let lastChartPushTs = 0;
let chartBucket = { streamMax: 0, detMax: 0, recMax: 0, otherMax: 0, totalMax: 0, budgetLast: 250, cpuSum: 0, tempSum: 0, count: 0 };

export function syncLegendUI() {
    document.querySelectorAll('[data-series]').forEach((el) => {
        el.classList.toggle('off', visibleSeries[el.getAttribute('data-series')] === false);
    });
}

export function toggleSeries(key) {
    if (!(key in visibleSeries)) return;
    visibleSeries[key] = !visibleSeries[key];
    syncLegendUI();
    try {
        localStorage.setItem('domru_chart_series', JSON.stringify(visibleSeries));
    } catch (e) { }
    drawPerfChart();
}

function getNiceMaxMs(rawMax) {
    const steps = [10, 20, 40, 60, 100, 150, 200, 300, 500];
    for (const s of steps) {
        if (rawMax <= s) return s;
    }
    return Math.ceil(rawMax / 200) * 200;
}

export function pushChartPoint(streamMs, detMs, recMs, otherMs, totalMs, budgetMs, cpuPct, tempC) {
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
    const activeMs = [];
    if (visibleSeries.stream) activeMs.push(...chartHistory.stream);
    if (visibleSeries.det) activeMs.push(...chartHistory.det);
    if (visibleSeries.rec) activeMs.push(...chartHistory.rec);
    if (visibleSeries.other) activeMs.push(...chartHistory.other);
    if (visibleSeries.total) activeMs.push(...chartHistory.total, curBudget);
    return { niceMax: getNiceMaxMs(Math.max(...activeMs)), curBudget };
}

export function drawPerfChart() {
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

        ctx.save();
        ctx.lineTo(getX(values.length - 1), padTop + plotH);
        ctx.lineTo(getX(0), padTop + plotH);
        ctx.closePath();
        ctx.globalAlpha = 0.08;
        ctx.fillStyle = color;
        ctx.fill();
        ctx.restore();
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
export function initChart() {
    syncLegendUI();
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
}