"""MIT-licensed SolidWorks (.sldprt / .slddrw) technical specification & metadata extractor."""

from .analyzer import analyze_bytes, analyze_file, extract_bytes
from .container import Blob, Container, ContainerError, open_container, parse_container_bytes

__version__ = "0.1.0"
__all__ = [
    "Blob",
    "Container",
    "ContainerError",
    "analyze_bytes",
    "analyze_file",
    "extract_bytes",
    "open_container",
    "parse_container_bytes",
]
