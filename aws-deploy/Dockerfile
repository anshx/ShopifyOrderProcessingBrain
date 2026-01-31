# Browser Streaming Container with Playwright Observation
FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive

# Install dependencies
RUN apt-get update && apt-get install -y \
    python3 \
    python3-pip \
    wget \
    gnupg \
    xvfb \
    x11vnc \
    fluxbox \
    novnc \
    websockify \
    supervisor \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install Chrome
RUN wget -q -O - https://dl.google.com/linux/linux_signing_key.pub | apt-key add - \
    && echo "deb [arch=amd64] http://dl.google.com/linux/chrome/deb/ stable main" >> /etc/apt/sources.list.d/google-chrome.list \
    && apt-get update \
    && apt-get install -y google-chrome-stable \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
RUN pip3 install playwright websockets fastapi uvicorn

# Install Playwright browsers
RUN playwright install chromium

# Create app directory
WORKDIR /app

# Copy application files
COPY browser_streaming_server.py /app/
COPY supervisord.conf /etc/supervisor/conf.d/

# Expose ports
# 6080 - noVNC web interface
# 8000 - FastAPI for agent communication
EXPOSE 6080 8000

# Set display
ENV DISPLAY=:99

# Start supervisor
CMD ["/usr/bin/supervisord", "-c", "/etc/supervisor/conf.d/supervisord.conf"]
