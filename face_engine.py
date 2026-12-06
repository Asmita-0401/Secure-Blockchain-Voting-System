"""
AetherVote face recognition engine.

Replaces the old Haar-cascade + LBPH pipeline (frontal-only, well-lit faces)
with:

* YuNet face detector   (opencv_zoo)  - robust to pose/angle/scale/lighting
* Facial landmark alignment via a similarity transform - normalizes head angle,
  distance and expression before encoding
* SFace face embedding  (opencv_zoo)  - 128-D pretrained embedding, compared
  with cosine similarity (~99.4% accuracy on LFW)

Enrollment: several captured samples are aligned, encoded and averaged into one
embedding stored as ``face_data/<voter_id>/embedding.npy``.
Verification: one captured sample is aligned, encoded and compared against the
stored embedding with a configurable cosine-similarity threshold.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(BASE_DIR, "models")
FACE_DATA_DIR = os.path.join(BASE_DIR, "face_data")

YUNET_MODEL = os.path.join(MODEL_DIR, "yunet.onnx")
SFACE_MODEL = os.path.join(MODEL_DIR, "sface.onnx")

# Canonical landmark positions for a 112 x 112 aligned face.
# Order: right eye, left eye, nose, right mouth corner, left mouth corner.
_ALIGN_DST = np.array([
    [38.2946, 51.6963],
    [73.5318, 51.5014],
    [56.0252, 71.7366],
    [41.5493, 92.3655],
    [70.7299, 92.2041],
], dtype=np.float32)

# Cosine-similarity threshold. Same person typically scores well above 0.6;
# different people score well below 0.5.
COSINE_THRESHOLD = 0.55


@dataclass
class FaceDetection:
    box: np.ndarray        # [x, y, w, h]
    landmarks: np.ndarray  # shape (5, 2) in (x, y)
    score: float


class FaceEngine:
    """YuNet detection + landmark alignment + SFace embedding."""

    def __init__(
        self,
        yunet_model: str = YUNET_MODEL,
        sface_model: str = SFACE_MODEL,
        input_size: tuple[int, int] = (320, 320),
    ) -> None:
        if not os.path.exists(yunet_model):
            raise FileNotFoundError(f"YuNet model not found: {yunet_model}")
        if not os.path.exists(sface_model):
            raise FileNotFoundError(f"SFace model not found: {sface_model}")

        self.detector = cv2.FaceDetectorYN_create(
            yunet_model, "", input_size, score_threshold=0.6, nms_threshold=0.3
        )
        self.recognizer = cv2.FaceRecognizerSF_create(sface_model, "")
        self.input_size = input_size

    # ------------------------------------------------------------------ #
    # Detection
    # ------------------------------------------------------------------ #
    def detect(self, frame_bgr: np.ndarray) -> list[FaceDetection]:
        """Return all faces found in ``frame_bgr``."""
        h, w = frame_bgr.shape[:2]
        self.detector.setInputSize((w, h))
        _, faces = self.detector.detect(frame_bgr)
        if faces is None or len(faces) == 0:
            return []

        detections: list[FaceDetection] = []
        for row in faces:
            x, y, w, h = row[0:4].astype(int)
            score = float(row[14])
            landmarks = np.array([
                [row[4], row[5]],
                [row[6], row[7]],
                [row[8], row[9]],
                [row[10], row[11]],
                [row[12], row[13]],
            ], dtype=np.float32)
            detections.append(FaceDetection(
                box=np.array([x, y, w, h], dtype=int),
                landmarks=landmarks,
                score=score,
            ))
        return detections

    # ------------------------------------------------------------------ #
    # Alignment
    # ------------------------------------------------------------------ #
    @staticmethod
    def _similarity_transform(
        src_landmarks: np.ndarray,
        dst_size: tuple[int, int] = (112, 112),
    ) -> np.ndarray:
        """Similarity transform that levels the eyes and scales to dst_size."""
        src = src_landmarks.astype(np.float32)
        dst = _ALIGN_DST.copy()
        dst[:, 0] *= dst_size[0] / 112.0
        dst[:, 1] *= dst_size[1] / 112.0

        transform, _ = cv2.estimateAffinePartial2D(src, dst, method=cv2.LMEDS)
        if transform is None:
            transform = np.array([[1, 0, 0], [0, 1, 0]], dtype=np.float32)
        return transform

    def align(
        self,
        frame_bgr: np.ndarray,
        detection: FaceDetection,
        face_size: tuple[int, int] = (112, 112),
        padding: float = 0.5,
    ) -> Optional[np.ndarray]:
        """Crop the face with padding and align via landmark similarity transform."""
        x, y, w, h = detection.box
        pad_w = int(w * padding)
        pad_h = int(h * padding)
        x0 = max(0, x - pad_w)
        y0 = max(0, y - pad_h)
        x1 = min(frame_bgr.shape[1], x + w + pad_w)
        y1 = min(frame_bgr.shape[0], y + h + pad_h)

        face_roi = frame_bgr[y0:y1, x0:x1]
        if face_roi.size == 0:
            return None

        lm = detection.landmarks.copy()
        lm[:, 0] -= x0
        lm[:, 1] -= y0

        transform = self._similarity_transform(lm, face_size)
        aligned = cv2.warpAffine(face_roi, transform, face_size,
                                 flags=cv2.INTER_LINEAR)
        return aligned

    # ------------------------------------------------------------------ #
    # Embedding
    # ------------------------------------------------------------------ #
    def embed(self, aligned_face_bgr: np.ndarray) -> np.ndarray:
        """Return the SFace 128-D embedding for an aligned face."""
        if aligned_face_bgr.shape[:2] != (112, 112):
            aligned_face_bgr = cv2.resize(aligned_face_bgr, (112, 112))
        feature = self.recognizer.feature(aligned_face_bgr)
        feature = np.asarray(feature, dtype=np.float32).flatten()
        norm = np.linalg.norm(feature)
        if norm > 0:
            feature = feature / norm
        return feature

    @staticmethod
    def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
        a = np.asarray(a, dtype=np.float32).flatten()
        b = np.asarray(b, dtype=np.float32).flatten()
        denom = float(np.linalg.norm(a) * np.linalg.norm(b))
        if denom == 0:
            return 0.0
        return float(np.dot(a, b) / denom)

    # ------------------------------------------------------------------ #
    # Enrollment / verification helpers
    # ------------------------------------------------------------------ #
    def voter_dir(self, voter_id: int) -> str:
        return os.path.join(FACE_DATA_DIR, str(voter_id))

    def save_embedding(self, voter_id: int, embedding: np.ndarray) -> str:
        d = self.voter_dir(voter_id)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "embedding.npy")
        np.save(path, np.asarray(embedding, dtype=np.float32))
        return path

    def load_embedding(self, voter_id: int) -> Optional[np.ndarray]:
        path = os.path.join(self.voter_dir(voter_id), "embedding.npy")
        if not os.path.exists(path):
            return None
        return np.load(path)

    def embed_from_frame(
        self,
        frame_bgr: np.ndarray,
        require_single: bool = True,
    ) -> tuple[Optional[np.ndarray], Optional[FaceDetection]]:
        """Detect, align and embed the best face in a frame.

        Returns ``(embedding, detection)`` or ``(None, None)`` when no usable
        face is found.
        """
        detections = self.detect(frame_bgr)
        if not detections:
            return None, None
        if require_single and len(detections) != 1:
            return None, None

        best = max(detections, key=lambda d: float(d.score))
        aligned = self.align(frame_bgr, best)
        if aligned is None:
            return None, None
        return self.embed(aligned), best
