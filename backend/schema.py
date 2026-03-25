"""
Shared type definitions used across the backend.
cedar_auth.py imports MemoryBucketName from here — now mapped to signal domains.
"""
from __future__ import annotations

from typing import Literal

# Cedar authorization resource types — maps to signal domains + canvas
MemoryBucketName = Literal[
    "academic", "career", "profile", "goals", "canvas", "*"
]
