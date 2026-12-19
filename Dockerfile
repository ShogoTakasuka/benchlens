# BenchLens Dockerfile
# Multi-stage build: React frontend (Vite) + Python FastAPI backend

# Stage 1: Build the frontend. Always build from source so that a stale
# frontend/dist left in a developer checkout can never end up in the image.
FROM node:18-alpine AS frontend-builder

WORKDIR /frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY frontend/ ./
RUN rm -rf dist && npm run build

# Stage 2: Python backend with built frontend
FROM python:3.11-slim

# Limit glibc to two arenas so memory is released more readily after AI requests.
ENV MALLOC_ARENA_MAX=2

ARG INSTALL_LLM_CLI=none
ARG CLAUDE_CLI_VERSION=2.1.329
ARG CODEX_CLI_VERSION=0.172.0
RUN ["/bin/bash", "-o", "pipefail", "-ec", "\
    case \"$INSTALL_LLM_CLI\" in \
      none) exit 0 ;; \
      claude|codex|both) ;; \
      *) echo 'INSTALL_LLM_CLI must be none, claude, codex, or both' >&2; exit 1 ;; \
    esac; \
    apt-get update; apt-get install -y --no-install-recommends curl; \
    rm -rf /var/lib/apt/lists/*; \
    if [[ $INSTALL_LLM_CLI == claude || $INSTALL_LLM_CLI == both ]]; then \
      curl -fsSL https://claude.ai/install.sh | bash -s \"$CLAUDE_CLI_VERSION\"; \
      ln -s /root/.local/bin/claude /usr/local/bin/claude; \
      installed=$(claude --version); \
      if [[ $installed != \"$CLAUDE_CLI_VERSION (Claude Code)\" ]]; then \
        echo \"Unexpected Claude CLI version: $installed\" >&2; exit 1; \
      fi; \
    fi; \
    if [[ $INSTALL_LLM_CLI == codex || $INSTALL_LLM_CLI == both ]]; then \
      curl -fsSL https://chatgpt.com/codex/install.sh | sh -s -- --release \"$CODEX_CLI_VERSION\"; \
      ln -s /root/.local/bin/codex /usr/local/bin/codex; \
      installed=$(codex --version); \
      if [[ $installed != \"codex-cli $CODEX_CLI_VERSION\" ]]; then \
        echo \"Unexpected Codex CLI version: $installed\" >&2; exit 1; \
      fi; \
    fi"]

# Set working directory
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source code (all Python files)
COPY main.py .
COPY request_limits.py .
COPY relay.py .
COPY models.py .
COPY database.py .
COPY auth_router.py .
COPY manage_users.py .
COPY profiles_router.py .
COPY proxy_policy.py .
COPY logutil.py .
COPY llm_registry.py .
COPY llm_mouths ./llm_mouths
RUN python -c 'import llm_mouths; assert llm_mouths.__version__ == "1.0.0.dev21"'

# Create data directory for SQLite database
RUN mkdir -p /app/data

# Copy built frontend from stage 1
COPY --from=frontend-builder /frontend/dist ./frontend/dist

# Expose port 8081 for the mobile app backend
EXPOSE 8081

# Health check endpoint
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://localhost:8081/health', timeout=5.0)" || exit 1

# Run the application
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8081", "--loop", "asyncio", "--http", "h11"]
