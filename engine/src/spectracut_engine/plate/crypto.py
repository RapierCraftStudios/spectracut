"""Cryptomatte decoding (numpy): object-name hash -> float id, and mask extraction from the CryptoObject layers.

Layers are the Render Layers outputs ``CryptoObject00..NN`` as (H, W, 4) float32 arrays holding (id, coverage, id, coverage)
pairs per rank. Used to isolate the insert, the catcher planes or a caption object by name.
"""
from __future__ import annotations

import struct

import numpy as np


def murmur3_32(data: bytes, seed: int = 0) -> int:
    c1, c2 = 0xCC9E2D51, 0x1B873593
    h = seed & 0xFFFFFFFF
    n = len(data) // 4
    for i in range(n):
        k = struct.unpack_from("<I", data, i * 4)[0]
        k = (k * c1) & 0xFFFFFFFF; k = ((k << 15) | (k >> 17)) & 0xFFFFFFFF; k = (k * c2) & 0xFFFFFFFF
        h ^= k; h = ((h << 13) | (h >> 19)) & 0xFFFFFFFF; h = (h * 5 + 0xE6546B64) & 0xFFFFFFFF
    tail = data[n * 4:]; k = 0
    if len(tail) >= 3: k ^= tail[2] << 16
    if len(tail) >= 2: k ^= tail[1] << 8
    if len(tail) >= 1:
        k ^= tail[0]; k = (k * c1) & 0xFFFFFFFF; k = ((k << 15) | (k >> 17)) & 0xFFFFFFFF; k = (k * c2) & 0xFFFFFFFF; h ^= k
    h ^= len(data); h ^= h >> 16; h = (h * 0x85EBCA6B) & 0xFFFFFFFF; h ^= h >> 13; h = (h * 0xC2B2AE35) & 0xFFFFFFFF; h ^= h >> 16
    return h


def name_to_id(name: str) -> np.float32:
    h = murmur3_32(name.encode("utf-8"))
    mant = h & ((1 << 23) - 1); exp = (h >> 23) & 255
    if exp in (0, 255): exp ^= 1
    bits = (h & 0x80000000) | (exp << 23) | mant
    return np.frombuffer(struct.pack("<I", bits), dtype=np.float32)[0]


def mask_for(layers, name: str) -> np.ndarray:
    """Coverage (H, W) float32 of the object called ``name`` from a list of CryptoObject layers."""
    target = name_to_id(name)
    cov = None
    for L in layers:
        a = np.asarray(L, dtype=np.float32)
        for k in (0, 2):
            c = np.where(a[..., k] == target, a[..., k + 1], 0.0)
            cov = c if cov is None else cov + c
    return np.clip(cov, 0, 1)
