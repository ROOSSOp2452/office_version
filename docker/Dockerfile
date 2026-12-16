# Supply an operator-verified ubuntu:24.04@sha256:... reference.
ARG UBUNTU_IMAGE
FROM ${UBUNTU_IMAGE}
ARG APT_SNAPSHOT
ARG PYTHON_WINDOWS_VERSION=3.13.5
ARG PYTHON_WINDOWS_SHA256
ARG INNO_VERSION=6.7.4
ARG INNO_SHA256
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    WINEDEBUG=-all WINEARCH=win64 WINEPREFIX=/opt/wine
# Bootstrap CA certificates before accessing HTTPS snapshots.
RUN apt-get update -o APT::Update::Error-Mode=any && \
    apt-get install -y --no-install-recommends ca-certificates && \
    rm -rf /var/lib/apt/lists/*

RUN test -n "$APT_SNAPSHOT" && \
    sed -i "s|http://archive.ubuntu.com/ubuntu/|http://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|g; s|http://security.ubuntu.com/ubuntu/|http://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|g" /etc/apt/sources.list.d/ubuntu.sources && \
    dpkg --add-architecture i386 && apt-get update -o APT::Update::Error-Mode=any && apt-get install -y --no-install-recommends \
    python3 python3-venv python3-dev binutils gcc wine wine64 wine32:i386 xvfb xauth curl ca-certificates \
    libgl1 libegl1 libopengl0 libxkbcommon0 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 \
    libxcb-shape0 libxcb-xinerama0 libxcb-randr0 libxcb-render-util0 libdbus-1-3 libnss3 libasound2t64 \
    && rm -rf /var/lib/apt/lists/*
RUN test -n "$PYTHON_WINDOWS_SHA256" && curl --fail --location --retry 3 \
    "https://www.python.org/ftp/python/${PYTHON_WINDOWS_VERSION}/python-${PYTHON_WINDOWS_VERSION}-amd64.exe" -o /tmp/python.exe \
    && echo "$PYTHON_WINDOWS_SHA256  /tmp/python.exe" | sha256sum -c - \
    && xvfb-run -a wine /tmp/python.exe /quiet InstallAllUsers=0 TargetDir=C:\\Python Include_test=0 Include_launcher=0 Include_doc=0 \
    && rm /tmp/python.exe
RUN test -n "$INNO_SHA256" && curl --fail --location --retry 3 \
    "https://github.com/jrsoftware/issrc/releases/download/is-$(echo "$INNO_VERSION" | tr . _)/innosetup-${INNO_VERSION}.exe" -o /tmp/inno.exe \
    && echo "$INNO_SHA256  /tmp/inno.exe" | sha256sum -c - \
    && xvfb-run -a wine /tmp/inno.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR=C:\\InnoSetup \
    && rm /tmp/inno.exe
# Only dependency locks enter the image. Source is supplied read-only per job.
COPY requirements.desktop.txt /opt/locks/requirements.desktop.txt
RUN python3 -m venv /opt/linux && /opt/linux/bin/pip install --no-deps -r /opt/locks/requirements.desktop.txt \
    && /opt/linux/bin/pip check \
    && xvfb-run -a wine C:\\Python\\python.exe -m pip install --no-deps -r Z:\\opt\\locks\\requirements.desktop.txt \
    && xvfb-run -a wine C:\\Python\\python.exe -m pip check \
    && chmod -R a+rX /opt/wine
COPY builder-entrypoint.sh /usr/local/bin/builder-entrypoint
RUN chmod 755 /usr/local/bin/builder-entrypoint
WORKDIR /tmp
ENTRYPOINT ["/usr/local/bin/builder-entrypoint"]
