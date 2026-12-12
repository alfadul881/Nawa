# Official Playwright image: Python + Chromium + system deps preinstalled (version matches requirements.txt).
FROM mcr.microsoft.com/playwright/python:v1.66.0-noble
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 NAWA_DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --break-system-packages -r requirements.txt
COPY nawa ./nawa
EXPOSE 8000
CMD ["python3", "-m", "uvicorn", "nawa.server:app", "--host", "0.0.0.0", "--port", "8000"]
