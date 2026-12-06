
import os
import cv2
import numpy as np
from face_engine import FaceEngine, FACE_DATA_DIR

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LEGACY_DIR = os.path.join(BASE_DIR, "face_data_legacy")

def main():
    print("Legacy face directory:", LEGACY_DIR)
    print("Active face directory:", FACE_DATA_DIR)

    if not os.path.isdir(LEGACY_DIR):
        print("ERROR: face_data_legacy directory was not found.")
        return

    engine = FaceEngine()

    for voter_id in sorted(os.listdir(LEGACY_DIR)):
        source_dir = os.path.join(LEGACY_DIR, voter_id)

        if not os.path.isdir(source_dir) or not voter_id.isdigit():
            continue

        target_dir = os.path.join(FACE_DATA_DIR, voter_id)
        output_file = os.path.join(target_dir, "embedding.npy")

        if os.path.exists(output_file):
            print(f"Voter {voter_id}: embedding already exists; skipping.")
            continue

        os.makedirs(target_dir, exist_ok=True)

        image_files = [
            f for f in os.listdir(source_dir)
            if f.lower().endswith((".jpg", ".jpeg", ".png", ".bmp", ".webp"))
        ]

        print(f"\nVoter {voter_id}: found {len(image_files)} images")

        embeddings = []

        for filename in image_files:
            image_path = os.path.join(source_dir, filename)
            frame = cv2.imread(image_path)

            if frame is None:
                print(f"  Could not read: {filename}")
                continue

            try:
                embedding, detection = engine.embed_from_frame(
                    frame, require_single=True
                )
                if embedding is not None:
                    embeddings.append(
                        np.asarray(embedding, dtype=np.float32).reshape(-1)
                    )
            except Exception as exc:
                print(f"  Failed {filename}: {exc}")

        if len(embeddings) < 3:
            print(
                f"  SKIPPED: only {len(embeddings)} usable images; "
                "at least 3 are required."
            )
            continue

        mean_embedding = np.mean(np.stack(embeddings), axis=0)
        norm = np.linalg.norm(mean_embedding)

        if norm == 0:
            print("  SKIPPED: invalid zero-length embedding.")
            continue

        mean_embedding = mean_embedding / norm
        np.save(output_file, mean_embedding.astype(np.float32))

        print(
            f"  SUCCESS: saved {output_file} "
            f"using {len(embeddings)} images."
        )

if __name__ == "__main__":
    main()
