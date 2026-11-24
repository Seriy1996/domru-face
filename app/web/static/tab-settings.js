let savedCameraId = "";
let savedDoorId = "";
let camerasLoaded = false;
let toastTimer = null;

function toggleAcc(headerEl) {
    const card = headerEl.closest('.acc-card');
    if (!card) return;
    const wasOpen = card.classList.contains('open');
    document.querySelectorAll('#tab-settings .acc-card.open').forEach(el => {
        el.classList.remove('open');
    });
    if (!wasOpen) {
        card.classList.add('open');
    }
}

function showToast(text, type = "info") {
    const el = document.getElementById('toast');
    if (!el) return;
    el.innerText = text;
    el.className = `toast show ${type}`;

    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
        el.classList.remove('show');
    }, 3500);
}

function toggleStreamSource() {
    const srcEl = document.getElementById('cfg-source');
    if (!srcEl) return;
    const isDomru = (srcEl.value === 'domru');
    const domruFields = document.getElementById('domru-fields');
    const urlFields = document.getElementById('url-fields');
    const doorCard = document.getElementById('door-settings-card');

    if (domruFields) domruFields.style.display = isDomru ? 'flex' : 'none';
    if (urlFields) urlFields.style.display = isDomru ? 'none' : 'flex';
    if (doorCard) doorCard.style.display = isDomru ? 'block' : 'none';

    if (isDomru && !camerasLoaded) {
        loadCameras();
    }
}

function updateDoorButtonVisibility(source) {
    const doorBtn = document.getElementById('btn-door');
    if (doorBtn) {
        doorBtn.style.display = (source === 'domru') ? 'block' : 'none';
    }
}

function toggleAutoOpen() {
    const autoEl = document.getElementById('cfg-auto');
    const autoFields = document.getElementById('auto-fields');
    if (autoEl && autoFields) {
        autoFields.style.display = autoEl.checked ? 'flex' : 'none';
    }
}

function toggleMqttFields() {
    const mqttEl = document.getElementById('cfg-mqtt');
    const mqttFields = document.getElementById('mqtt-fields');
    if (mqttEl && mqttFields) {
        mqttFields.style.display = mqttEl.checked ? 'flex' : 'none';
    }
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
    const srcEl = document.getElementById('cfg-source');
    if (srcEl && srcEl.value !== 'domru') return;

    const sel = document.getElementById('cfg-cam');
    const doorSel = document.getElementById('cfg-door');
    if (!sel || !doorSel) return;

    sel.innerHTML = '<option value="' + savedCameraId + '">Обновление списка...</option>';
    try {
        const res = await fetch('/api/cameras');
        const data = await res.json();
        const list = data.cameras || [];
        const doors = data.doors || [];

        if (!list.length) {
            sel.innerHTML = `<option value="${savedCameraId}">Камера ID: ${savedCameraId}</option>`;
        } else {
            sel.innerHTML = list.map(c =>
                `<option value="${c.id}">${c.name} (${c.id})</option>`
            ).join('');

            if (savedCameraId && !list.some(c => c.id === savedCameraId)) {
                sel.innerHTML += `<option value="${savedCameraId}">Текущая (${savedCameraId})</option>`;
            }
            if (savedCameraId) {
                sel.value = savedCameraId;
            }
        }

        doorSel.innerHTML = '<option value="">Автоматически по камере</option>' +
            doors.map(d => `<option value="${d.id}">${d.name}</option>`).join('');
        if (savedDoorId && doors.some(d => d.id === savedDoorId)) {
            doorSel.value = savedDoorId;
        }
        camerasLoaded = true;
    } catch (e) {
        sel.innerHTML = `<option value="${savedCameraId}">Камера ID: ${savedCameraId}</option>`;
    }
}

async function loadSettings() {
    const res = await fetch('/settings');
    const c = await res.json();
    const source = c.stream_source || "domru";
    savedCameraId = String(c.camera_id || "");
    savedDoorId = String(c.door_id || "");

    document.getElementById('cfg-source').value = source;
    document.getElementById('cfg-url').value = c.stream_url || "";
    toggleStreamSource();
    updateDoorButtonVisibility(source);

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
    document.getElementById('cfg-fps').value = c.fps;
    document.getElementById('v-fps').innerText = c.fps;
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
}

async function saveSettings() {
    const source = document.getElementById('cfg-source').value;
    const customUrl = document.getElementById('cfg-url').value.trim();

    if (source === 'url' && !customUrl) {
        showToast('❌ Укажите ссылку на видеопоток!', 'err');
        return;
    }

    showToast('⏳ Сохранение настроек...', 'info');

    const selectedCam = document.getElementById('cfg-cam').value.trim();
    const selectedDoor = document.getElementById('cfg-door').value.trim();
    savedCameraId = selectedCam;
    savedDoorId = selectedDoor;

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
        fps: parseInt(document.getElementById('cfg-fps').value, 10),
        light_stream: document.getElementById('cfg-ls').value === "1",
        camera_id: selectedCam,
        door_id: selectedDoor,
        mqtt_enabled: document.getElementById('cfg-mqtt').checked,
        mqtt_host: document.getElementById('cfg-mqtt-host').value.trim(),
        mqtt_port: parseInt(document.getElementById('cfg-mqtt-port').value, 10) || 1883,
        mqtt_user: document.getElementById('cfg-mqtt-user').value.trim(),
        mqtt_pass: document.getElementById('cfg-mqtt-pass').value,
        mqtt_client_id: document.getElementById('cfg-mqtt-cid').value.trim(),
        mqtt_topic_power: document.getElementById('cfg-mqtt-power').value.trim(),
        mqtt_topic_open: document.getElementById('cfg-mqtt-open').value.trim(),
        mqtt_topic_motion: document.getElementById('cfg-mqtt-motion').value.trim(),
    };

    const res = await fetch('/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    });
    const data = await res.json();
    showToast(data.ok ? `✅ ${data.message}` : `❌ ${data.message}`, data.ok ? 'ok' : 'err');

    if (data.ok) {
        updateDoorButtonVisibility(source);
        setTimeout(() => { switchTab('main'); }, 800);
    }
}

loadSettings();
