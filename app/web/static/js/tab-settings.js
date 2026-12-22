import {
    $,
    applyConfigFields,
    collectConfigFields,
    postJson,
    setText,
    showToast,
} from './utils.js';
import { openAuthModal } from './auth-modal.js';

const SETTINGS_SCHEMA = [
    ['cfg-source', 'stream_source', 'str', 'domru'],
    ['cfg-url', 'stream_url', 'str', ''],
    ['cfg-auto', 'auto_open', 'bool', false],
    ['cfg-cd', 'auto_open_cooldown', 'int', 15, 'v-cd'],
    ['cfg-analysis-size', 'analysis_size', 'int', 528, 'v-analysis-size'],
    ['cfg-minface', 'min_face_px', 'int', 60, 'v-minface'],
    ['cfg-sharp', 'min_sharpness', 'int', 35, 'v-sharp'],
    ['cfg-det', 'det_threshold', 'float', 0.50, 'v-det'],
    ['cfg-sim', 'similarity_threshold', 'float', 0.40, 'v-sim'],
    ['cfg-crop', 'crop_x', 'int', 0, 'v-crop'],
    ['cfg-idle-fps', 'idle_fps', 'int', 1, 'v-idle-fps'],
    ['cfg-fps', 'fps', 'int', 4, 'v-fps'],
    ['cfg-ls', 'light_stream', 'bool_str', true],
    ['cfg-mqtt', 'mqtt_enabled', 'bool', false],
    ['cfg-mqtt-host', 'mqtt_host', 'str', 'mqtt.dealgate.ru'],
    ['cfg-mqtt-port', 'mqtt_port', 'int', 1883],
    ['cfg-mqtt-user', 'mqtt_user', 'str', ''],
    ['cfg-mqtt-pass', 'mqtt_pass', 'raw', ''],
    ['cfg-mqtt-cid', 'mqtt_client_id', 'str', 'intercom-domru'],
    ['cfg-mqtt-power', 'mqtt_topic_power', 'str', 'intercom-domru/power'],
    ['cfg-mqtt-open', 'mqtt_topic_open', 'str', 'intercom-domru/open'],
    ['cfg-mqtt-motion', 'mqtt_topic_motion', 'str', 'intercom-domru/motion'],
];

let savedCameraId = '';
let savedDoorId = '';
let camerasLoaded = false;
let probedWidth = 0;
let probedHeight = 0;
let probedFps = 0;
let probedBitrate = 0;

export const resetCamerasLoaded = () => { camerasLoaded = false; };

export function toggleAcc(headerEl) {
    const card = headerEl.closest('.acc-card');
    const wasOpen = card?.classList.contains('open');
    document.querySelectorAll('#tab-settings .acc-card.open').forEach((el) => el.classList.remove('open'));
    if (card && !wasOpen) card.classList.add('open');
}

function applyStreamLimits() {
    const sizeEl = $('cfg-analysis-size');
    if (sizeEl) {
        const minSide = Math.min(probedWidth, probedHeight);
        const maxSide = minSide > 0 ? Math.max(240, Math.min(1080, minSide)) : 640;
        sizeEl.max = String(maxSide);
        let curSize = parseInt(sizeEl.value, 10) || 528;
        if (curSize > maxSide) {
            curSize = maxSide;
            sizeEl.value = String(curSize);
            setText('v-analysis-size', curSize);
        }
    }

    const idleEl = $('cfg-idle-fps');
    const activeEl = $('cfg-fps');
    if (idleEl && activeEl) {
        const maxFps = probedFps > 0 ? Math.max(1, Math.min(30, probedFps)) : 15;
        idleEl.max = String(maxFps);
        activeEl.max = String(maxFps);
        let aVal = Math.min(maxFps, parseInt(activeEl.value, 10) || 4);
        let iVal = Math.min(aVal, parseInt(idleEl.value, 10) || 1);
        activeEl.value = String(aVal);
        idleEl.value = String(iVal);
        setText('v-fps', aVal);
        setText('v-idle-fps', iVal);
    }
}

export function syncFpsSliders(changed) {
    let iVal = parseInt($('cfg-idle-fps').value, 10) || 1;
    let aVal = parseInt($('cfg-fps').value, 10) || 4;
    if (changed === 'idle' && iVal > aVal) $('cfg-fps').value = aVal = iVal;
    if (changed === 'active' && aVal < iVal) $('cfg-idle-fps').value = iVal = aVal;
    setText('v-idle-fps', iVal);
    setText('v-fps', aVal);
}

function formatBitrate(kbps) {
    if (!kbps || kbps <= 0) return '';
    return kbps >= 1000 ? ` • ${(kbps / 1000).toFixed(1)} Мбит/с` : ` • ${kbps} кбит/с`;
}

function updateStreamResUI(w, h, fps = 0, bitrate = 0, msg = '', color = '') {
    const el = $('stream-res-text');
    if (!el) return;
    if (msg) {
        el.style.color = color || '#79c0ff';
        el.innerText = msg;
        return;
    }
    const targetSide = parseInt($('cfg-analysis-size')?.value, 10) || 528;
    const side = Math.min(targetSide, w, h);
    const fpsPart = fps > 0 ? ` • ${fps} fps` : '';
    const brPart = formatBitrate(bitrate);
    el.style.color = w > 0 && h > 0 ? '#3fb950' : '#8b949e';
    el.innerText = w > 0 && h > 0
        ? `Поток: ${w}×${h}${fpsPart}${brPart} (анализ: ${side}×${side})`
        : 'Поток: не проверено';
}

export function onAnalysisSizeInput(val) {
    setText('v-analysis-size', val);
    if (probedWidth > 0 && probedHeight > 0) {
        updateStreamResUI(probedWidth, probedHeight, probedFps, probedBitrate);
    }
}

export async function probeStreamResolution() {
    const source = $('cfg-source').value;
    const camId = $('cfg-cam').value.trim();
    const customUrl = $('cfg-url').value.trim();
    if (source === 'domru' && !camId) return;
    if (source === 'url' && !customUrl) {
        probedWidth = probedHeight = probedFps = 0;
        applyStreamLimits();
        return updateStreamResUI(0, 0);
    }

    updateStreamResUI(0, 0, 0, '⏳ Проверка параметров потока...');
    try {
        const data = await postJson('/api/stream/probe', {
            stream_source: source,
            camera_id: camId,
            stream_url: customUrl,
            light_stream: $('cfg-ls').value === '1',
            analysis_size: parseInt($('cfg-analysis-size')?.value, 10) || 528,
        });
        probedWidth = data.ok ? data.width : 0;
        probedHeight = data.ok ? data.height : 0;
        probedFps = data.ok ? (data.fps || 0) : 0;
        applyStreamLimits();
        data.ok
            ? updateStreamResUI(probedWidth, probedHeight, probedFps)
            : updateStreamResUI(0, 0, 0, `❌ ${data.message}`, '#f85149');
    } catch {
        updateStreamResUI(0, 0, 0, '❌ Ошибка сети при проверке', '#f85149');
    }
}

export function toggleStreamSource() {
    const isDomru = $('cfg-source').value === 'domru';
    $('domru-fields').style.display = isDomru ? 'flex' : 'none';
    $('url-fields').style.display = isDomru ? 'none' : 'flex';
    if (isDomru && !camerasLoaded) loadCameras();
}

export const toggleAutoOpen = () => {
    $('auto-fields').style.display = $('cfg-auto').checked ? 'flex' : 'none';
};

export const toggleMqttFields = () => {
    $('mqtt-fields').style.display = $('cfg-mqtt').checked ? 'flex' : 'none';
};

export async function testMqtt(kind) {
    showToast('⏳ Отправка тестового сигнала...', 'info');
    try {
        const data = await postJson('/api/mqtt/test', { kind });
        showToast(data.ok ? `✅ ${data.message}` : `❌ ${data.message}`, data.ok ? 'ok' : 'err');
    } catch {
        showToast('❌ Ошибка сети при тесте MQTT', 'err');
    }
}

export async function loadCameras() {
    if ($('cfg-source').value !== 'domru') return;
    const sel = $('cfg-cam');
    const doorSel = $('cfg-door');
    sel.innerHTML = `<option value="${savedCameraId}">Обновление списка...</option>`;
    try {
        const { cameras = [], doors = [] } = await (await fetch('/api/cameras')).json();
        sel.innerHTML = cameras.length
            ? cameras.map((c) => `<option value="${c.id}">${c.name} (${c.id})</option>`).join('')
            : `<option value="${savedCameraId}">Камера ID: ${savedCameraId}</option>`;
        if (savedCameraId && cameras.length && !cameras.some((c) => c.id === savedCameraId)) {
            sel.innerHTML += `<option value="${savedCameraId}">Текущая (${savedCameraId})</option>`;
        }
        if (savedCameraId) sel.value = savedCameraId;

        doorSel.innerHTML = doors.length
            ? doors.map((d) => `<option value="${d.id}">${d.name}</option>`).join('')
            : (savedDoorId ? `<option value="${savedDoorId}">Замок (${savedDoorId})</option>` : '<option value="">Нет доступных замков</option>');
        if (savedDoorId && doors.some((d) => d.id === savedDoorId)) doorSel.value = savedDoorId;

        camerasLoaded = true;
        if (sel.value && probedWidth === 0) await probeStreamResolution();
    } catch {
        sel.innerHTML = `<option value="${savedCameraId}">Камера ID: ${savedCameraId}</option>`;
    }
}

export async function loadSettings() {
    const c = await (await fetch('/settings')).json();
    savedCameraId = String(c.camera_id || '');
    savedDoorId = String(c.door_id || '');
    probedWidth = Number(c.stream_width) || 0;
    probedHeight = Number(c.stream_height) || 0;
    probedFps = Number(c.stream_fps) || 0;

    applyStreamLimits();
    applyConfigFields(c, SETTINGS_SCHEMA);
    updateStreamResUI(probedWidth, probedHeight, probedFps);
    toggleStreamSource();
    toggleAutoOpen();
    toggleMqttFields();

    const isDomru = (c.stream_source || 'domru') === 'domru';
    $('btn-door').style.display = isDomru ? 'block' : 'none';
    if (isDomru && c.authenticated === false) openAuthModal();
}

export async function saveSettings(onSavedSwitchTab) {
    const payload = collectConfigFields(SETTINGS_SCHEMA);
    if (payload.stream_source === 'url' && !payload.stream_url) {
        return showToast('❌ Укажите ссылку на видеопоток!', 'err');
    }
    showToast('⏳ Сохранение настроек...', 'info');

    savedCameraId = $('cfg-cam').value.trim();
    savedDoorId = $('cfg-door').value.trim();
    Object.assign(payload, {
        camera_id: savedCameraId,
        door_id: savedDoorId,
        stream_width: probedWidth,
        stream_height: probedHeight,
        stream_fps: probedFps,
    });

    const data = await postJson('/settings', payload);
    showToast(data.ok ? `✅ ${data.message}` : `❌ ${data.message}`, data.ok ? 'ok' : 'err');
    if (data.ok) {
        $('btn-door').style.display = payload.stream_source === 'domru' ? 'block' : 'none';
        if (onSavedSwitchTab) setTimeout(() => onSavedSwitchTab('main'), 800);
    }
}
