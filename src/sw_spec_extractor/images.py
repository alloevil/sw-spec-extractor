"""Extract embedded PNG previews, MBD view images, and drawing sheet images (MIT)."""

from __future__ import annotations

import base64
from typing import Any

from .container import Container

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def extract_images(container: Container, *, include_base64: bool = False) -> list[dict[str, Any]]:
    """Collect all PNG streams stored in the SolidWorks container."""
    images: list[dict[str, Any]] = []
    for blob in container.blobs:
        if blob.data.startswith(PNG_SIGNATURE):
            entry: dict[str, Any] = {
                "stream": blob.name,
                "size_bytes": len(blob.data),
            }
            if include_base64:
                entry["data_url"] = "data:image/png;base64," + base64.b64encode(blob.data).decode(
                    "ascii"
                )
            else:
                entry["bytes"] = blob.data
            images.append(entry)
    return images
