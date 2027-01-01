# The reader: Docling (with CPU-only PyTorch), RapidOCR and a headless Chromium.
# About 3.9 GB of layers (packages 2.3 GB, PyTorch's CPU build among them; Docling's models
# 0.8 GB; Chromium 0.5 GB), which is why it is a container of its own: nothing else needs it.
FROM python:3.11-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright HF_HOME=/models/huggingface

# libgl1 and libglib2.0-0: OpenCV's needs (RapidOCR uses it to read pictures).
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY deploy/reader/requirements.txt ./
RUN pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu

# Chromium without its window parts (the "headless shell"), and the system libraries it needs.
RUN playwright install --with-deps --only-shell chromium

# The models, downloaded once at build time, so a running reader never downloads anything:
# page layout, table structure, the picture classifier, and RapidOCR's models (one run on
# a blank picture fetches those).
RUN docling-tools models download layout tableformer picture_classifier rapidocr \
        -o /models/docling \
    && python -c "from rapidocr import RapidOCR; from PIL import Image; import io; \
b = io.BytesIO(); Image.new('RGB', (64, 32), 'white').save(b, 'PNG'); RapidOCR()(b.getvalue())"

COPY reader/ reader/

# Not root, and offline: the models are all here already.
ENV HF_HUB_OFFLINE=1
RUN useradd --system --uid 10001 reader
USER reader
EXPOSE 8400
CMD ["python", "-m", "reader"]
