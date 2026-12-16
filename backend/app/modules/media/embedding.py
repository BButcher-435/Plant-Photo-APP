"""Image embeddings for visual similarity search (``media_embeddings``, pgvector).

An :class:`ImageEmbedder` turns an EXIF-transposed RGB image into a vector of
``dimension`` floats. Vectors of different model versions are not comparable,
so each embedder declares ``model_version`` and only versions listed in
``app.modules.media.models.EMBEDDING_MODEL_VERSIONS`` (each has its own
partial HNSW index) can be stored.

The default :class:`GrayscaleThumbnailEmbedder` is deterministic and needs no
model: the image is reduced to a 32 x 16 grayscale thumbnail (512 values),
mean-centred and L2-normalised, so the cosine similarity of two embeddings is
the correlation of their thumbnails. Re-encodings, recompressions and resized
copies of one photo stay near 1.0; unrelated photos scatter around 0. It
catches near-duplicates (with the perceptual hashes) until a learned
embedding model replaces it as a new model version.
"""

from __future__ import annotations

import math
from typing import Final, Protocol, runtime_checkable

import numpy as np
from PIL import Image

from app.modules.media.models import EMBEDDING_DIM, EMBEDDING_MODEL_VERSION

# Thumbnail of the default embedder: THUMBNAIL_WIDTH x THUMBNAIL_HEIGHT pixels.
THUMBNAIL_WIDTH: Final = 32
THUMBNAIL_HEIGHT: Final = 16


@runtime_checkable
class ImageEmbedder(Protocol):
    """Computes the embedding of an image (one model version)."""

    @property
    def model_name(self) -> str: ...

    @property
    def model_version(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed(self, image: Image.Image) -> list[float]:
        """Embedding of ``image`` (RGB, EXIF orientation already applied).

        CPU bound: callers on an event loop run it in a worker thread.
        """
        ...


class GrayscaleThumbnailEmbedder:
    """Deterministic default embedder: 32 x 16 grayscale thumbnail, mean-centred, unit length.

    A uniform image has no variation to correlate; it is mapped to the
    constant unit vector, which is orthogonal to every other (mean-centred)
    embedding and identical to the embedding of any other uniform image.
    """

    model_name: Final = "grayscale-thumbnail-32x16"
    model_version: Final = EMBEDDING_MODEL_VERSION
    dimension: Final = EMBEDDING_DIM

    def embed(self, image: Image.Image) -> list[float]:
        thumbnail = image.convert("L").resize(
            (THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT), Image.Resampling.BOX
        )
        values = np.asarray(thumbnail, dtype=np.float64).reshape(-1)
        centred = values - values.mean()
        norm = float(np.linalg.norm(centred))
        if norm < 1e-9:
            return [1.0 / math.sqrt(self.dimension)] * self.dimension
        return [float(value) for value in centred / norm]


def cosine_similarity(
    a: list[float] | tuple[float, ...], b: list[float] | tuple[float, ...]
) -> float:
    """Cosine similarity of two vectors of equal length (0.0 when one is all zeros)."""
    if len(a) != len(b):
        msg = "vectors must have the same dimension"
        raise ValueError(msg)
    left = np.asarray(a, dtype=np.float64)
    right = np.asarray(b, dtype=np.float64)
    denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
    if denominator == 0.0:
        return 0.0
    return float(np.dot(left, right) / denominator)
