# ---- Stage 1: build the MassBank tools (validator + SPLASH helper) ----
FROM docker.io/eclipse-temurin:25-jdk AS tools
ARG CLI_TOOLS_VERSION=v1.4
ARG CLI_TOOLS_SHA256=397ce0765e3bc567a029013b9814dc7d0cb84f4342db7017150b8b74296be377
WORKDIR /opt/massbank-tools
RUN apt-get update && apt-get install -y --no-install-recommends unzip \
 && rm -rf /var/lib/apt/lists/*
# Official MassBank validator; build fails if the file's fingerprint doesn't match
ADD https://github.com/MassBank/MassBank-cli-tools/releases/download/${CLI_TOOLS_VERSION}/MassBank-cli-tools-${CLI_TOOLS_VERSION}.zip /tmp/cli-tools.zip
RUN echo "${CLI_TOOLS_SHA256}  /tmp/cli-tools.zip" | sha256sum -c - \
 && unzip -q /tmp/cli-tools.zip -d /opt/massbank-tools \
 && rm /tmp/cli-tools.zip
# Our SPLASH helper, compiled against the SPLASH library inside Validator.jar
COPY tools/splash-helper/SplashGenerator.java splash-helper/
RUN javac --release 25 -cp MassBank-cli-tools/lib/Validator.jar \
      -d splash-helper splash-helper/SplashGenerator.java

# ---- Stage 2: the portal ----
FROM docker.io/library/python:3.14-slim
# uv is pinned so image builds use a stable installer version.
COPY --from=ghcr.io/astral-sh/uv:0.11.19 /uv /uvx /bin/
# Java 25 runtime from the official Temurin image
COPY --from=docker.io/eclipse-temurin:25-jre /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk \
    PATH=/app/.venv/bin:/opt/java/openjdk/bin:$PATH
# git: pushes records to the contributor's fork
RUN apt-get update && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project --no-editable
COPY . .
COPY --from=tools /opt/massbank-tools /opt/massbank-tools

# runtime/ = uploads and git clones (a storage volume in Kubernetes);
# the tools live outside it so a volume can never hide them.
ENV RUNTIME_DIR=/app/runtime \
    TOOLS_DIR=/opt/massbank-tools
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:application --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*'"]
