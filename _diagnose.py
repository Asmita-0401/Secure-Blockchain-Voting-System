import sys
sys.path.insert(0, '.')
from face_engine import FaceEngine
import numpy as np

e = FaceEngine()

# Test self-similarity
v = np.random.randn(128).astype(np.float32)
sim = e.cosine_similarity(v, v)
print(f'Self-similarity: {sim:.4f}')

# Test with random vector
v2 = np.random.randn(128).astype(np.float32)
sim2 = e.cosine_similarity(v, v2)
print(f'Random similarity: {sim2:.4f}')

# Test save/load
e.save_embedding(1, v)
loaded = e.load_embedding(1)
print(f'Save/load match: {np.allclose(v, loaded)}')

# Test no face
blank = np.zeros((480, 640, 3), dtype=np.uint8)
emb, det = e.embed_from_frame(blank)
print(f'No face test: emb={emb is None}, det={det is None}')

print('Engine test complete')