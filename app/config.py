import json
import os
import threading

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT_DIR, "data")
CONFIG_PATH = os.path.join(DATA_DIR, "settings.json")

DEFAULT_CONFIG = {
    "stream_source": "domru",
    "stream_url": "",
    "camera_id": "",
    "door_id": "",
    "auto_open": False,
    "auto_open_cooldown": 15,
    "light_stream": True,
    "stream_width": 0,
    "stream_height": 0,
    "stream_fps": 0,
    "stream_bitrate": 0,
    "analysis_size": 528,
    "idle_fps": 1,
    "fps": 4,
    "crop_x": 0,
    "min_face_px": 60,
    "min_sharpness": 35,
    "similarity_threshold": 0.40,
    "det_threshold": 0.50,
    "mqtt_enabled": False,
    "mqtt_host": "mqtt.dealgate.ru",
    "mqtt_port": 1883,
    "mqtt_user": "",
    "mqtt_pass": "",
    "mqtt_client_id": "intercom-domru",
    "mqtt_topic_power": "intercom-domru/power",
    "mqtt_topic_open": "intercom-domru/open",
    "mqtt_topic_motion": "intercom-domru/motion",
}

_LOCK = threading.Lock()
_CURRENT: dict = dict(DEFAULT_CONFIG)


def load_config() -> dict:
    global _CURRENT
    with _LOCK:
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                merged = dict(DEFAULT_CONFIG)
                merged.update(saved)
                if merged.get("crop_x", 0) > 100:
                    merged["crop_x"] = min(100, round(merged["crop_x"] * 100 / 432))
                _CURRENT = merged
            except Exception:
                pass
        return dict(_CURRENT)


def save_config(updates: dict) -> dict:
    global _CURRENT
    with _LOCK:
        cfg = dict(_CURRENT)
        source_changed = False

        if "stream_source" in updates:
            src = str(updates["stream_source"]).strip()
            if src in ("domru", "url") and src != cfg.get("stream_source"):
                cfg["stream_source"] = src
                source_changed = True
        if "stream_url" in updates:
            new_url = str(updates["stream_url"]).strip()
            if new_url != cfg.get("stream_url"):
                cfg["stream_url"] = new_url
                source_changed = True
        if "camera_id" in updates:
            cid = str(updates["camera_id"]).strip()
            if cid and cid != cfg.get("camera_id"):
                cfg["camera_id"] = cid
                source_changed = True
        if "light_stream" in updates:
            new_ls = bool(updates["light_stream"])
            if new_ls != cfg.get("light_stream"):
                cfg["light_stream"] = new_ls
                source_changed = True

        if source_changed:
            cfg["stream_width"] = 0
            cfg["stream_height"] = 0
            cfg["stream_fps"] = 0
            cfg["stream_bitrate"] = 0

        if "stream_width" in updates:
            cfg["stream_width"] = max(0, int(updates["stream_width"]))
        if "stream_height" in updates:
            cfg["stream_height"] = max(0, int(updates["stream_height"]))
        if "stream_fps" in updates:
            cfg["stream_fps"] = max(0, min(60, int(updates["stream_fps"])))
        if "stream_bitrate" in updates:
            cfg["stream_bitrate"] = max(0, int(updates["stream_bitrate"]))

        max_side = min(cfg["stream_width"], cfg["stream_height"])
        max_analysis = max(240, min(1080, max_side)) if max_side > 0 else 640
        if "analysis_size" in updates:
            cfg["analysis_size"] = max(
                240, min(max_analysis, int(updates["analysis_size"]))
            )
        elif max_side > 0 and cfg["analysis_size"] > max_analysis:
            cfg["analysis_size"] = max_analysis

        max_fps = max(1, min(30, cfg["stream_fps"])) if cfg["stream_fps"] > 0 else 15
        if "idle_fps" in updates:
            cfg["idle_fps"] = max(1, min(max_fps, int(updates["idle_fps"])))
        if "fps" in updates:
            cfg["fps"] = max(1, min(max_fps, int(updates["fps"])))
        cfg["fps"] = min(cfg["fps"], max_fps)
        cfg["idle_fps"] = min(cfg["idle_fps"], cfg["fps"])

        if "door_id" in updates:
            cfg["door_id"] = str(updates["door_id"]).strip()
        if "auto_open" in updates:
            cfg["auto_open"] = bool(updates["auto_open"])
        if "auto_open_cooldown" in updates:
            cfg["auto_open_cooldown"] = max(
                5, min(120, int(updates["auto_open_cooldown"]))
            )
        if "crop_x" in updates:
            cfg["crop_x"] = max(0, min(100, int(updates["crop_x"])))
        if "min_face_px" in updates:
            cfg["min_face_px"] = max(20, min(200, int(updates["min_face_px"])))
        if "min_sharpness" in updates:
            cfg["min_sharpness"] = max(0, min(150, int(updates["min_sharpness"])))
        if "similarity_threshold" in updates:
            cfg["similarity_threshold"] = round(
                max(0.20, min(0.85, float(updates["similarity_threshold"]))), 2
            )
        if "det_threshold" in updates:
            cfg["det_threshold"] = round(
                max(0.30, min(0.95, float(updates["det_threshold"]))), 2
            )
        if "mqtt_enabled" in updates:
            cfg["mqtt_enabled"] = bool(updates["mqtt_enabled"])
        if "mqtt_host" in updates:
            host = str(updates["mqtt_host"]).strip()
            if host:
                cfg["mqtt_host"] = host
        if "mqtt_port" in updates:
            cfg["mqtt_port"] = max(1, min(65535, int(updates["mqtt_port"])))
        if "mqtt_user" in updates:
            cfg["mqtt_user"] = str(updates["mqtt_user"]).strip()
        if "mqtt_pass" in updates:
            cfg["mqtt_pass"] = str(updates["mqtt_pass"])
        if "mqtt_client_id" in updates:
            cid = str(updates["mqtt_client_id"]).strip()
            if cid:
                cfg["mqtt_client_id"] = cid
        for key in ("mqtt_topic_power", "mqtt_topic_open", "mqtt_topic_motion"):
            if key in updates:
                val = str(updates[key]).strip()
                if val:
                    cfg[key] = val

        _CURRENT = cfg
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return dict(_CURRENT)


def get_config() -> dict:
    with _LOCK:
        return dict(_CURRENT)


load_config()
