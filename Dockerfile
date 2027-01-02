FROM python:3.12-slim

LABEL org.opencontainers.image.source="https://github.com/KazKozDev/footnote-mcp" \
      org.opencontainers.image.description="MCP server for source-grounded web research" \
      org.opencontainers.image.licenses="MIT" \
      io.modelcontextprotocol.server.name="io.github.KazKozDev/footnote-mcp"

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

# OCR engine for scanned PDFs.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

# Install the packaged server and the browser used by automatic fallback.
COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
RUN pip install . && python -m playwright install --with-deps chromium

# The default remains stdio for `docker run -i --rm footnote-mcp`. Hosted platforms
# can override CMD with the Uvicorn command documented in render.yaml.
CMD ["footnote-mcp"]
