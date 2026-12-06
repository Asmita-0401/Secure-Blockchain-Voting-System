import sys
sys.path.insert(0, '.')
from face_engine import FaceEngine
import os

# Check if any voter has embedding
e = FaceEngine()

# Look for existing embeddings
data_dir = 'face_data'
if os.path.exists(data_dir):
    voters = os.listdir(data_dir)
    print(f'Voters with face_data: {voters}')
else:
    print('face_data directory does not exist')

# Check legacy directory
legacy_dir = 'face_data_legacy'
if os.path.exists(legacy_dir):
    voters = os.listdir(legacy_dir)
    print(f'Voters in legacy: {voters[:5]}...')
else:
    print('face_data_legacy directory does not exist')