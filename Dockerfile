FROM ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f AS uv

FROM python:3.12-bookworm@sha256:5f0cc9bc924d72614831d2b1575de5d7c4114609a0d42ca60dfc2f0abca10dd6
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never
WORKDIR /opt/ruledrift
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --group experiment --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --group experiment --no-editable

# --base reads a mounted repository that belongs to another user
RUN git config --system --add safe.directory /project && mkdir /out && chown 1000:1000 /out
ENV PATH=/opt/venv/bin:$PATH
USER 1000:1000
WORKDIR /project
ENTRYPOINT ["ruledrift"]
CMD ["check", "/project", "--verify-repro", "--no-cache", "--out", "/out"]
