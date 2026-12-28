# The public demo: Meko and Factback in one container, with nothing kept when it stops.
FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates procps && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home demo
USER demo
WORKDIR /home/demo/app
ENV PATH=/home/demo/.local/bin:$PATH PYTHONUNBUFFERED=1
RUN curl -fsSL https://mekodata.ai/install.sh | sh -s -- --no-service --non-interactive
COPY --chown=demo factback factback
COPY --chown=demo start.sh .
CMD ["sh", "start.sh", "python", "-m", "factback.public"]
