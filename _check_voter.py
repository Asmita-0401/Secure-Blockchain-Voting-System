import sys
sys.path.insert(0, '.')
from face_engine import FaceEngine
import numpy as np
import os

e = FaceEngine()

# Check voter 1's embedding
emb = e.load_embedding(1)
if emb is not None:
    print(f'Voter 1 embedding: shape={emb.shape}, norm={np.linalg.norm(emb):.4f}')
    # Test similarity with self
    sim = e.cosine_similarity(emb, emb)
    print(f'Self-similarity: {sim:.4f} (threshold 0.55)')
else:
    print('Voter 1 has NO embedding - needs re-registration!')

# Also check if there are other voters
data_dir = 'face_data'
if os.path.exists(data_dir):
    for v in os.listdir(data_dir):
        emb = e.load_embedding(int(v))
        status = 'HAS embedding' if emb is not None else 'NO embedding'
        print(f'Voter {v}: {status}')