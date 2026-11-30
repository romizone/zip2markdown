"""zip2md — turn a ZIP of mixed documents into one clean Markdown file."""

import os as _os

# numpy for Intel Macs (macOS 13 wheel) ships OpenBLAS, which starts one thread per
# logical CPU and keeps them spinning between calls. The PDF layout engine only does
# small matrix work with it, while ONNX Runtime has its own pool and Vision OCR needs
# the CPU on Intel. Must be set before numpy is first imported. No effect on Apple
# Silicon (numpy uses Accelerate there). An explicit setting is kept.
_os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

__version__ = "1.3.2"
