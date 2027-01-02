# annocrew with label-studio 1.23.2 from PyPI, the release annocrew's tests run on, served by uWSGI, Label Studio's
# own production server. (Label Studio's Docker image heartexlabs/label-studio:1.23.2 reports version 1.23.0,
# so annocrew refuses to start on it.)
FROM python:3.12.16-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

# annocrew from PyPI, or a wheel file put in this folder (ANNOCREW_PACKAGE in .env). The version is set only here.
ARG ANNOCREW_PACKAGE=annocrew==0.2.0
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*  # for uWSGI
RUN --mount=type=bind,target=/tmp/context cd /tmp/context \
    && pip install --no-cache-dir --root-user-action=ignore "$ANNOCREW_PACKAGE" "label-studio[uwsgi]==1.23.2"
RUN useradd --uid 1001 --create-home annocrew && install -d -o annocrew /data
USER annocrew
ENV DJANGO_SETTINGS_MODULE=annocrew.settings LABEL_STUDIO_BASE_DATA_DIR=/data PYTHONUNBUFFERED=1

# Apply database migrations, then serve on port 8000, which only the proxy reaches (uWSGI options as in
# Label Studio's deploy/uwsgi.ini)
CMD python -m django migrate --no-input \
    && exec uwsgi --http :8000 --module label_studio.core.wsgi:application --master --processes 4 --need-app \
       --die-on-term --enable-threads --lazy-apps --buffer-size 65535 --post-buffering 4096 --http-timeout 300
