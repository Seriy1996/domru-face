import { initChart, toggleSeries } from './chart.js';
import { handleCameraStatus, openDoor, renderFrameBlob } from './tab-camera.js';
import {
    delFace,
    getLatestFaceLogs,
    handleBaseLogs,
    loadList,
    saveFromHistory,
    setLatestFaceLogs,
} from './tab-base.js';
import {
    closeAuthModal,
    initAuthPhoneInput,
    openAuthModal,
    requestAuthSms,
    sendAuthPhone,
    setOnAuthSuccess,
    verifyAuthSms,
} from './auth-modal.js';
import {
    loadCameras,
    loadSettings,
    onAnalysisSizeInput,
    probeStreamResolution,
    resetCamerasLoaded,
    saveSettings,
    syncFpsSliders,
    toggleAcc,
    toggleAutoOpen,
    toggleMqttFields,
    toggleStreamSource,
    testMqtt,
} from './tab-settings.js';
import { initSettingsUI } from './ui-builder.js';

function switchTab(tabName) {
    document.querySelectorAll('.tab-pane').forEach((el) => el.classList.remove('active'));
    document.querySelectorAll('.tab-btn').forEach((el) => el.classList.remove('active'));
    document.getElementById(`tab-${tabName}`)?.classList.add('active');
    document.getElementById(`btn-tab-${tabName}`)?.classList.add('active');

    if (tabName === 'base') {
        handleBaseLogs(getLatestFaceLogs(), true);
        loadList();
    }
    if (tabName === 'main') {
        requestAnimationFrame(() => window.dispatchEvent(new Event('resize')));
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
                    setLatestFaceLogs(d.logs);
                    handleBaseLogs(d.logs, false);
                }
            } catch { }
        } else {
            renderFrameBlob(ev.data);
        }
    };
    ws.onclose = () => setTimeout(connectWS, 1500);
    ws.onerror = () => ws.close();
}

Object.assign(window, {
    switchTab,
    toggleSeries,
    openDoor,
    saveFromHistory,
    delFace,
    openAuthModal,
    closeAuthModal,
    sendAuthPhone,
    requestAuthSms,
    verifyAuthSms,
    toggleAcc,
    syncFpsSliders,
    onAnalysisSizeInput,
    toggleStreamSource,
    toggleAutoOpen,
    toggleMqttFields,
    testMqtt,
    loadCameras,
    probeStreamResolution,
    saveSettings: () => saveSettings(switchTab),
});

setOnAuthSuccess(async () => {
    resetCamerasLoaded();
    await loadCameras();
});

initSettingsUI();
initAuthPhoneInput();
initChart();
loadSettings();
loadList();
connectWS();
