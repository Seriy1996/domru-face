import asyncio
import time
from datetime import datetime

import numpy as np
from PIL import Image

from app.config import get_config
from app.face_engine import YuNetSFacePipeline

DEFAULT_MIN_FACE_PX = 60
DEFAULT_MIN_SHARPNESS = 35
KNOWN_CACHE_TTL = 5.0
UNKNOWN_CACHE_TTL = 2.0
UNKNOWN_PROBE_LIMIT = 3


def _iou(box_a: tuple[int, int, int, int], box_b: tuple[int, int, int, int]) -> float:
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b
    iw = max(0, min(ax2, bx2) - max(ax1, bx1))
    ih = max(0, min(ay2, by2) - max(ay1, by1))
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = (ax2 - ax1) * (ay2 - ay1)
    area_b = (bx2 - bx1) * (by2 - by1)
    return inter / max(1, area_a + area_b - inter)


def _is_frontal_face(kps: np.ndarray) -> bool:
    rx, ry = float(kps.item(0, 0)), float(kps.item(0, 1))
    lx, ly = float(kps.item(1, 0)), float(kps.item(1, 1))
    nx, ny = float(kps.item(2, 0)), float(kps.item(2, 1))
    mry = float(kps.item(3, 1))
    mly = float(kps.item(4, 1))

    eye_dx = abs(lx - rx)
    eye_dy = abs(ly - ry)
    if eye_dx < 10.0:
        return False
    if (eye_dy / eye_dx) > 0.45:
        return False
    eye_mid_x = 0.5 * (rx + lx)
    yaw_ratio = abs(nx - eye_mid_x) / eye_dx
    if yaw_ratio > 0.42:
        return False
    eye_mid_y = 0.5 * (ry + ly)
    mouth_mid_y = 0.5 * (mry + mly)
    return eye_mid_y < ny < mouth_mid_y


def _calc_face_sharpness(
    clean_img: Image.Image, box: tuple[int, int, int, int]
) -> float:
    x1, y1, x2, y2 = box
    w, h = clean_img.size
    cx1, cy1 = max(0, x1), max(0, y1)
    cx2, cy2 = min(w, x2), min(h, y2)
    if (cx2 - cx1) < 20 or (cy2 - cy1) < 20:
        return 0.0
    crop = (
        clean_img.crop((cx1, cy1, cx2, cy2))
        .resize((64, 64), Image.BILINEAR)
        .convert("L")
    )
    arr = np.asarray(crop, dtype=np.float32)
    gx = np.diff(arr, axis=1)
    gy = np.diff(arr, axis=0)
    return float(np.mean(gx * gx) + np.mean(gy * gy))


def _norm_box(box: tuple[int, int, int, int], img_w: int, img_h: int) -> list[float]:
    x1, y1, x2, y2 = box
    w = max(1, img_w)
    h = max(1, img_h)
    return [
        round(x1 / w, 4),
        round(y1 / h, 4),
        round(x2 / w, 4),
        round(y2 / h, 4),
    ]


class FaceTracker:
    def __init__(self, pipeline: YuNetSFacePipeline) -> None:
        self.pipeline = pipeline
        self.cache: list[tuple[tuple[int, int, int, int], str, float, float, int]] = []
        self.streaks: dict[str, int] = {}
        self.first_seen_ts: float | None = None
        self._session_recognized: bool = False
        self.last_rec_summary: str = ""

    def reset(self) -> None:
        self.cache.clear()
        self.streaks.clear()
        self.first_seen_ts = None
        self._session_recognized = False

    async def process_faces(
        self,
        clean_img: Image.Image,
        faces: list[dict],
    ) -> tuple[str, list[dict], list[dict], tuple[str, float] | None, float]:
        if not faces:
            self.reset()
            idle_text = "Никого нет перед дверью"
            if self.last_rec_summary:
                idle_text = f"{idle_text} • {self.last_rec_summary}"
            return idle_text, [], [], None, 0.0

        now_mono = time.monotonic()
        if self.first_seen_ts is None:
            self.first_seen_ts = now_mono

        cfg = get_config()
        img_w, img_h = clean_img.size
        scale_factor = min(img_w, img_h) / 640.0
        min_face_px = max(
            24, int(cfg.get("min_face_px", DEFAULT_MIN_FACE_PX) * scale_factor)
        )
        min_sharpness = float(cfg.get("min_sharpness", DEFAULT_MIN_SHARPNESS))
        sim_thresh = float(cfg.get("similarity_threshold", 0.40))

        overlay_faces: list[dict] = []
        history_faces: list[dict] = []
        recognized_person: tuple[str, float] | None = None
        new_cache: list[tuple[tuple[int, int, int, int], str, float, float, int]] = []
        new_streaks: dict[str, int] = {}
        lines: list[str] = []
        rec_ms_total = 0.0

        for face in faces:
            box = face["box"]
            x1, y1, x2, y2 = box
            face_size = min(x2 - x1, y2 - y1)
            rel_box = _norm_box(box, img_w, img_h)

            if face_size < min_face_px:
                overlay_faces.append({"box": rel_box, "name": "Далеко", "score": 0.0})
                lines.append(f"Далеко ({face_size}px)")
                continue

            if not _is_frontal_face(face["kps"]):
                overlay_faces.append({"box": rel_box, "name": "Профиль", "score": 0.0})
                lines.append("Профиль")
                continue

            prev_hit = None
            for c_box, c_name, c_score, c_ts, c_hits in self.cache:
                iou_min = 0.25 if c_name != "Неизвестный" else 0.45
                if _iou(box, c_box) > iou_min:
                    prev_hit = (c_name, c_score, c_ts, c_hits)
                    break

            use_cache = False
            prev_unknown_hits = 0
            if prev_hit is not None:
                c_name, c_score, c_ts, c_hits = prev_hit
                if c_name != "Неизвестный":
                    use_cache = (now_mono - c_ts) < KNOWN_CACHE_TTL
                else:
                    prev_unknown_hits = c_hits
                    use_cache = (c_hits >= UNKNOWN_PROBE_LIMIT) and (
                        (now_mono - c_ts) < UNKNOWN_CACHE_TTL
                    )

            if use_cache and prev_hit is not None:
                name, score, orig_ts, orig_hits = prev_hit
                new_cache.append((box, name, score, orig_ts, orig_hits))
                if name != "Неизвестный":
                    new_streaks[name] = self.streaks.get(name, 2)
            else:
                if min_sharpness > 0:
                    sharpness = _calc_face_sharpness(clean_img, box)
                    if sharpness < min_sharpness:
                        label = f"Смазано ({int(sharpness)})"
                        overlay_faces.append(
                            {"box": rel_box, "name": label, "score": 0.0}
                        )
                        lines.append(label)
                        continue

                t1 = time.perf_counter()
                emb = await asyncio.to_thread(
                    self.pipeline.get_embedding, clean_img, face["kps"]
                )
                name, score = self.pipeline.identify(emb)
                rec_ms_total += (time.perf_counter() - t1) * 1000

                if name != "Неизвестный":
                    inc = 2 if score >= (sim_thresh + 0.07) else 1
                    streak = self.streaks.get(name, 0) + inc
                    new_streaks[name] = streak
                    if streak >= 2:
                        new_cache.append((box, name, score, now_mono, 0))
                        elapsed = max(0.0, now_mono - self.first_seen_ts)
                        now_dt = datetime.now()
                        print(
                            f"[{now_dt.strftime('%Y-%m-%d %H:%M:%S')}] "
                            f"Распознан: {name} (сходство={score:.2f}, за {elapsed:.2f}с)"
                        )
                else:
                    hits = prev_unknown_hits + 1
                    new_cache.append((box, name, score, now_mono, hits))

            confirmed = name == "Неизвестный" or new_streaks.get(name, 0) >= 2
            if name != "Неизвестный" and confirmed:
                if recognized_person is None or score > recognized_person[-1]:
                    recognized_person = (name, score)
                if not self._session_recognized:
                    self._session_recognized = True
                    elapsed = max(0.0, now_mono - self.first_seen_ts)
                    hm_str = datetime.now().strftime("%H:%M")
                    self.last_rec_summary = (
                        f"Последний: {name} за {elapsed:.2f}с ({hm_str})"
                    )

            display_name = name if confirmed else f"{name}?"
            overlay_faces.append(
                {"box": rel_box, "name": display_name, "score": round(score, 2)}
            )
            if confirmed:
                history_faces.append(
                    {"box": list(box), "name": display_name, "score": round(score, 2)}
                )
            lines.append(f"{display_name} ({score:.2f})")

        self.cache = new_cache
        self.streaks = new_streaks
        status_text = "В кадре: " + ", ".join(lines)
        return (
            status_text,
            overlay_faces,
            history_faces,
            recognized_person,
            rec_ms_total,
        )
