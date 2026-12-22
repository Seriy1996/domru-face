import math
import os
import threading

import numpy as np
import onnxruntime as ort
from PIL import Image

from app.config import get_config

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS_DIR = os.path.join(ROOT_DIR, "models")
KNOWN_DIR = os.path.join(ROOT_DIR, "data", "known_faces")

YUNET_PATH = os.path.join(MODELS_DIR, "face_detection_yunet_320_int8.onnx")
SFACE_PATH = os.path.join(MODELS_DIR, "face_recognition_sface_2021dec_int8.onnx")

INPUT_W, INPUT_H = 640, 640

ARCFACE_DST = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float32,
)


def create_ort_session(model_path: str, threads: int = 2) -> ort.InferenceSession:
    opts = ort.SessionOptions()
    opts.log_severity_level = 3
    opts.intra_op_num_threads = threads
    opts.inter_op_num_threads = 1
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(model_path, opts, providers=["CPUExecutionProvider"])


def align_face_pil(pil_img: Image.Image, landmarks: np.ndarray) -> Image.Image:
    src = landmarks.astype(np.float32)
    dst = ARCFACE_DST

    src_mean = src.mean(axis=0)
    dst_mean = dst.mean(axis=0)
    src_c = src - src_mean
    dst_c = dst - dst_mean

    u, _, vt = np.linalg.svd(dst_c.T @ src_c)
    r = u @ vt
    if np.linalg.det(r) < 0:
        u[:, -1] *= -1
        r = u @ vt

    scale = np.trace(dst_c.T @ src_c @ r.T) / np.sum(src_c**2)
    m = scale * r
    t = dst_mean - m @ src_mean

    inv_m = np.linalg.inv(m)
    inv_t = -inv_m @ t
    coeffs = (
        float(inv_m.item(0, 0)),
        float(inv_m.item(0, 1)),
        float(inv_t.item(0)),
        float(inv_m.item(1, 0)),
        float(inv_m.item(1, 1)),
        float(inv_t.item(1)),
    )
    return pil_img.transform((112, 112), Image.AFFINE, coeffs, resample=Image.BILINEAR)


class YuNetSFacePipeline:
    def __init__(self) -> None:
        self.det_sess = create_ort_session(YUNET_PATH, threads=2)
        self.rec_sess = create_ort_session(SFACE_PATH, threads=3)

        det_in = next(iter(self.det_sess.get_inputs()))
        self.det_input = det_in.name
        self.det_h = 320
        self.det_w = 320

        self.rec_input = next(iter(self.rec_sess.get_inputs())).name
        self.strides = (8, 16, 32)
        self.known_db: list[tuple[str, np.ndarray]] = []
        self.db_lock = threading.Lock()
        self._tls = threading.local()

    def _get_det_blob(self, det_img: Image.Image) -> np.ndarray:
        blob = getattr(self._tls, "det_blob", None)
        if blob is None:
            blob = np.empty((1, 3, self.det_h, self.det_w), dtype=np.float32)
            self._tls.det_blob = blob
        rgb = np.asarray(det_img, dtype=np.float32)
        blob[0, 0] = rgb[:, :, 2]
        blob[0, 1] = rgb[:, :, 1]
        blob[0, 2] = rgb[:, :, 0]
        return blob

    def _get_rec_blob(self, aligned_img: Image.Image) -> np.ndarray:
        blob = getattr(self._tls, "rec_blob", None)
        if blob is None:
            blob = np.empty((1, 3, 112, 112), dtype=np.float32)
            self._tls.rec_blob = blob
        rgb = np.asarray(aligned_img, dtype=np.float32)
        blob[0, 0] = rgb[:, :, 2]
        blob[0, 1] = rgb[:, :, 1]
        blob[0, 2] = rgb[:, :, 0]
        return blob

    def detect_faces(
        self, pil_img: Image.Image, score_thresh: float | None = None
    ) -> list[dict]:
        if score_thresh is None:
            score_thresh = float(get_config().get("det_threshold", 0.50))

        sq_thresh = score_thresh * score_thresh
        orig_w, orig_h = pil_img.size
        det_w, det_h = self.det_w, self.det_h
        det_img = (
            pil_img
            if (orig_w == det_w and orig_h == det_h)
            else pil_img.resize((det_w, det_h), Image.BOX)
        )
        blob = self._get_det_blob(det_img)

        outputs = self.det_sess.run(None, {self.det_input: blob})
        scale_x = orig_w / det_w
        scale_y = orig_h / det_h

        candidates = []
        for idx, stride in enumerate(self.strides):
            cls = next(iter(outputs[idx]))
            obj = next(iter(outputs[idx + 3]))
            bbox = next(iter(outputs[idx + 6]))
            kps = next(iter(outputs[idx + 9]))

            raw_scores = cls[:, 0] * obj[:, 0]
            valid = next(iter(np.where(raw_scores > sq_thresh)))
            if len(valid) == 0:
                continue

            cols = det_w // stride
            for v in valid:
                row = v // cols
                col = v % cols
                cx = (col + bbox[v, 0]) * stride
                cy = (row + bbox[v, 1]) * stride
                bw = math.exp(bbox[v, 2]) * stride
                bh = math.exp(bbox[v, 3]) * stride

                x1 = (cx - bw / 2) * scale_x
                y1 = (cy - bh / 2) * scale_y
                x2 = (cx + bw / 2) * scale_x
                y2 = (cy + bh / 2) * scale_y

                if (x2 - x1) < 22 or (y2 - y1) < 22:
                    continue

                pts = np.zeros((5, 2), dtype=np.float32)
                for p in range(5):
                    pts[p, 0] = (col + kps[v, p * 2]) * stride * scale_x
                    pts[p, 1] = (row + kps[v, p * 2 + 1]) * stride * scale_y

                candidates.append(
                    {
                        "box": (int(x1), int(y1), int(x2), int(y2)),
                        "kps": pts,
                        "score": float(math.sqrt(max(0.0, float(raw_scores[v])))),
                    }
                )

        if len(candidates) <= 1:
            return candidates

        candidates.sort(key=lambda x: x["score"], reverse=True)
        kept = []
        for cand in candidates:
            bx1, by1, bx2, by2 = cand["box"]
            is_dup = False
            for k in kept:
                kx1, ky1, kx2, ky2 = k["box"]
                inter_w = max(0, min(bx2, kx2) - max(bx1, kx1))
                inter_h = max(0, min(by2, ky2) - max(by1, ky1))
                inter = inter_w * inter_h
                area_b = (bx2 - bx1) * (by2 - by1)
                area_k = (kx2 - kx1) * (ky2 - ky1)
                if inter / max(1, area_b + area_k - inter) > 0.35:
                    is_dup = True
                    break
            if not is_dup:
                kept.append(cand)
        return kept

    def get_embedding(self, pil_img: Image.Image, landmarks: np.ndarray) -> np.ndarray:
        aligned = align_face_pil(pil_img, landmarks)
        blob = self._get_rec_blob(aligned)

        raw_out = next(iter(self.rec_sess.run(None, {self.rec_input: blob})))
        emb = raw_out.reshape(-1)
        norm = np.linalg.norm(emb)
        return emb / norm if norm > 0 else emb

    def load_known_faces(self) -> None:
        os.makedirs(KNOWN_DIR, exist_ok=True)
        new_db: list[tuple[str, np.ndarray]] = []
        exts = (".jpg", ".jpeg", ".png")
        for fname in sorted(os.listdir(KNOWN_DIR)):
            if not fname.lower().endswith(exts):
                continue
            path = os.path.join(KNOWN_DIR, fname)
            base, _ext = os.path.splitext(fname)
            person_name, *_ = base.rsplit("_", 1)
            try:
                img = Image.open(path).convert("RGB")
                faces = self.detect_faces(img, score_thresh=0.45)
                if not faces:
                    print(f"[!] На фото {path} лицо не найдено.")
                    continue
                first_face = next(iter(faces))
                emb = self.get_embedding(img, first_face["kps"])
                new_db.append((person_name, emb))
                print(f"[+] Эталон загружен: {person_name} ({fname})")
            except Exception as e:
                print(f"[!] Ошибка загрузки {path}: {e}")

        with self.db_lock:
            self.known_db = new_db

    def identify(self, emb: np.ndarray) -> tuple[str, float]:
        if not self.known_db:
            return "Неизвестный", 0.0
        threshold = float(get_config().get("similarity_threshold", 0.40))
        best_name = "Неизвестный"
        best_score = -1.0
        with self.db_lock:
            for name, ref_emb in self.known_db:
                score = float(np.dot(emb, ref_emb))
                if score > best_score:
                    best_score = score
                    best_name = name
        if best_score >= threshold:
            return best_name, best_score
        return "Неизвестный", best_score
