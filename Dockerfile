# Official Playwright image: Python + Chromium + system deps preinstalled (version matches requirements.txt).
FROM mcr.microsoft.com/playwright/python:v1.66.0-noble
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 NAWA_DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --break-system-packages -r requirements.txt
COPY nawa ./nawa
EXPOSE 8000
# A real (headed) Chromium on a virtual display: a normal browser, not the headless variant many sites reject.
ENV NAWA_HEADLESS=false
COPY entrypoint.sh /entrypoint.sh
CMD ["/bin/sh", "/entrypoint.sh"]
