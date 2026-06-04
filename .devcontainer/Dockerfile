# Use official Python 3.11 image as base
FROM mcr.microsoft.com/devcontainers/python:1-3.11-bullseye

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Install additional system dependencies
# Remove Yarn repo if present (GPG key issues cause build failures)
RUN rm -f /etc/apt/sources.list.d/yarn.list 2>/dev/null || true \
    && apt-get update && export DEBIAN_FRONTEND=noninteractive \
    && apt-get -y install --no-install-recommends \
        git \
        curl \
        wget \
        ca-certificates \
    && apt-get autoremove -y \
    && apt-get clean -y \
    && rm -rf /var/lib/apt/lists/*

# Install Python development tools
RUN pip install --upgrade pip setuptools wheel

# Pre-install common Python tools (optional, speeds up container creation)
RUN pip install \
    black \
    flake8 \
    pylint \
    pytest \
    ipython

# Set working directory
WORKDIR /workspace

# The requirements.txt will be installed via postCreateCommand
