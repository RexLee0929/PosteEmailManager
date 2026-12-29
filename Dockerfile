FROM python:3.11-slim-bookworm
WORKDIR /opt/PosteEmailManager
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 pem && useradd --uid 10001 --gid pem --create-home pem \
    && install -d -m 0700 -o pem -g pem /var/lib/posteemailmanager
COPY requirements.txt ./
RUN pip install --disable-pip-version-check --no-cache-dir -r requirements.txt && pip check
COPY LICENSE src/*.py ./
COPY src/static/ static/
COPY deploy/container.toml ./settings.toml
USER 10001:10001
EXPOSE 8787
ENTRYPOINT ["/bin/sh", "-c", "if [ \"$1\" = collector ]; then shift; exec python -B pem_collector.py \"$@\"; fi; if [ \"$1\" = gateway ]; then shift; exec python -B mail_gateway.py \"$@\"; fi; exec \"$@\"", "pem"]
CMD ["python", "app.py"]
