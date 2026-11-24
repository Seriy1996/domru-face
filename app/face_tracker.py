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
UNKNOWN_CACHE_TTL = 1.5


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


class FaceTracker:
    def __init__(self, pipeline: YuNetSFacePipeline) -> None:
        self.pipeline = pipeline
        self.cache: list[tuple[tuple[int, int, int, int], str, float, float]] = []
        self.streaks: dict[str, int] = {}

    def reset(self) -> None:
        self.cache.clear()
        self.streaks.clear()

    async def process_faces(
        self,
        clean_img: Image.Image,
        faces: list[dict],
    ) -> tuple[str, list[dict], list[dict], tuple[str, float] | None, float]:
        if not faces:
            self.reset()
            return "Никого нет перед дверью", [], [], None, 0.0

        cfg = get_config()
        min_face_px = int(cfg.get("min_face_px", DEFAULT_MIN_FACE_PX))
        min_sharpness = float(cfg.get("min_sharpness", DEFAULT_MIN_SHARPNESS))
        now_mono = time.monotonic()

        overlay_faces: list[dict] = []
        history_faces: list[dict] = []
        recognized_person: tuple[str, float] | None = None
        new_cache: list[tuple[tuple[int, int, int, int], str, float, float]] = []
        new_streaks: dict[str, int] = {}
        lines: list[str] = []
        rec_ms_total = 0.0

        for face in faces:
            box = face["box"]
            x1, y1, x2, y2 = box
            face_size = min(x2 - x1, y2 - y1)

            if face_size < min_face_px:
                overlay_faces.append({"box": list(box), "name": "Далеко", "score": 0.0})
                lines.append(f"Далеко ({face_size}px)")
                continue

            cached_hit = None
            for c_box, c_name, c_score, c_ts in self.cache:
                ttl = KNOWN_CACHE_TTL if c_name != "Неизвестный" else UNKNOWN_CACHE_TTL
                if (now_mono - c_ts) < ttl and _iou(box, c_box) > 0.50:
                    cached_hit = (c_name, c_score, c_ts)
                    break

            if cached_hit is not None:
                name, score, orig_ts = cached_hit
                new_cache.append((box, name, score, orig_ts))
                if name != "Неизвестный":
                    new_streaks[name] = self.streaks.get(name, 2)
            else:
                if min_sharpness > 0:
                    sharpness = _calc_face_sharpness(clean_img, box)
                    if sharpness < min_sharpness:
                        label = f"Смазано ({int(sharpness)})"
                        overlay_faces.append(
                            {"box": list(box), "name": label, "score": 0.0}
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
                    streak = self.streaks.get(name, 0) + 1
                    new_streaks[name] = streak
                    if streak >= 2:
                        new_cache.append((box, name, score, now_mono))
                        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        print(f"[{now_str}] Распознан: {name} (сходство={score:.2f})")
                else:
                    new_cache.append((box, name, score, now_mono))

            confirmed = name == "Неизвестный" or new_streaks.get(name, 0) >= 2
            if name != "Неизвестный" and confirmed:
                if recognized_person is None or score > recognized_person[-1]:
                    recognized_person = (name, score)

            display_name = name if confirmed else f"{name}?"
            item = {"box": list(box), "name": display_name, "score": round(score, 2)}
            overlay_faces.append(item)
            if confirmed:
                history_faces.append(item)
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
