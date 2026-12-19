---
name: docker
description: Images that build reproducibly, run small, and behave like the dev machine.
when_to_use: Writing a Dockerfile, debugging a container, or shipping to a PaaS that builds one.
tags: [docker, deployment, ops]
---

# Docker

## When to load this

Any Dockerfile, any "works locally, fails in the container", any deploy that builds
an image.

## Procedure

1. Pin the base image by tag and prefer a slim variant. `python:3.12-slim`, not
   `python:latest`.
2. Order layers by change frequency: system packages, then dependency manifest,
   then install, then your code. A code change should not reinstall dependencies.
3. Copy only what you need and use a `.dockerignore` (`.git`, `node_modules`,
   `__pycache__`, `*.zip`).
4. Run as a non-root user and set `PYTHONUNBUFFERED=1` so logs appear live.
5. Read `$PORT` from the environment and bind `0.0.0.0`. A container bound to
   127.0.0.1 is unreachable from outside and looks like a crash.
6. Add a healthcheck that hits a real endpoint, and keep the start command in
   `exec` form or a `sh -c` that forwards signals.

## Traps

- `COPY . .` before `pip install`, which rebuilds the world on every code change.
- Assuming the image has curl, git or bash; slim images often do not.
- Writing to the container filesystem and expecting it to persist. Use a volume or
  an external store.
- Secrets baked into layers via `ENV` or `COPY`; they stay in the image history.
- Ignoring build platform: an arm64 image will not run on an amd64 host without
  emulation.

## How you know you got it right

A clean build succeeds from scratch, the container starts and answers its health
endpoint, the process runs as non-root, and rebuilding after a code change reuses
the dependency layer.
