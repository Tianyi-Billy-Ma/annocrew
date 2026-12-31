# Label Studio's own production image (uWSGI), plus annocrew. Both are Apache-2.0.
FROM heartexlabs/label-studio:1.23.2@sha256:afcc516a22775a39d0d66f4c2ddc95d01be3e3d3862b21fcf4f9de34b4ad4e12

# What pip installs: annocrew from PyPI, or a wheel file put in this folder (ANNOCREW_PACKAGE in compose.yaml).
# --no-deps: the image already has label-studio 1.23.2, the release annocrew requires.
ARG ANNOCREW=annocrew==0.2.0
RUN --mount=type=bind,target=/tmp/context cd /tmp/context && pip install --no-cache-dir --no-deps "$ANNOCREW"

# Every Label Studio command in the image (migrations, uWSGI, the CLI) then runs with annocrew's settings
ENV DJANGO_SETTINGS_MODULE=annocrew.settings
