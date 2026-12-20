FROM python:3.13-slim-bookworm@sha256:a1165e272e578941b84abc79e4ab38a0305cd12803a5c4247979ac7655f4d641
RUN pip install --no-cache-dir httpx==0.28.1 aiohttp==3.11.11 pyyaml==6.0.2 numpy==2.1.3 pandas==2.2.3
COPY inputs/ /workspace/
RUN mkdir -p /workspace/delivery
WORKDIR /workspace
