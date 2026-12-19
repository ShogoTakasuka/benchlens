FROM mcr.microsoft.com/playwright/python:v1.65.2-noble
RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-noto-core fonts-noto-cjk fonts-noto-color-emoji ffmpeg \
    && dpkg-query -W -f='${binary:Package}\n' | \
       awk '/^fonts-/ && $0 !~ /^fonts-noto-/ {print}' > /tmp/demo-fonts-purge \
    && if [ -s /tmp/demo-fonts-purge ]; then \
         xargs -r apt-get purge -y -- < /tmp/demo-fonts-purge; \
       fi \
    && rm -f /tmp/demo-fonts-purge \
    && rm -rf /var/lib/apt/lists/*
# Prefer the base's Python package. Official browser images can omit the
# binding; in that case install only the matching binding inside this image.
RUN python -c 'import playwright.sync_api' || python -m pip install --no-cache-dir playwright==1.65.2
COPY fonts/99-demo-noto.conf /etc/fonts/local.conf
RUN fc-cache -f
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY Dockerfile /opt/demo-capture-Dockerfile
WORKDIR /capture
ENTRYPOINT ["python", "/capture/run.py"]
