# Operator-selected digest and snapshot remain part of the toolchain fingerprint.
ARG UBUNTU_IMAGE
FROM ${UBUNTU_IMAGE} AS base
ARG APT_SNAPSHOT
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# Bootstrap trust through the base image's HTTP Ubuntu sources.
RUN apt-get update -o APT::Update::Error-Mode=any && \
    apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/*
RUN test -n "$APT_SNAPSHOT" && \
    sed -i "s|http://archive.ubuntu.com/ubuntu/|https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|g; s|http://security.ubuntu.com/ubuntu/|https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|g" /etc/apt/sources.list.d/ubuntu.sources

FROM base AS runtime
ENV WINEDEBUG=-all WINEARCH=win64 WINEPREFIX=/opt/wine \
    WINEDLLOVERRIDES="icuuc,icuuc74,icudt74,icuin74,libgcc_s_seh-1,libstdc++-6=n;mscoree,mshtml,winebth=" \
    PIP_NO_CACHE_DIR=1
RUN dpkg --add-architecture i386 && apt-get update -o APT::Update::Error-Mode=any && \
    apt-get install -y --no-install-recommends curl gnupg python3 python3-venv binutils xvfb xauth \
    libgl1 libegl1 libopengl0 libxkbcommon0 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 \
    libxcb-shape0 libxcb-xinerama0 libxcb-randr0 libxcb-render-util0 libdbus-1-3 libnss3 libasound2t64 && \
    curl --fail --location --retry 3 https://dl.winehq.org/wine-builds/winehq.key -o /tmp/winehq.key && \
    echo 'd965d646defe94b3dfba6d5b4406900ac6c81065428bf9d9303ad7a72ee8d1b8  /tmp/winehq.key' | sha256sum -c - && \
    test "$(gpg --batch --show-keys --with-colons /tmp/winehq.key | awk -F: '$1 == "fpr" {print $10; exit}')" = D43F640145369C51D786DDEA76F1A20FF987672F && \
    gpg --batch --dearmor --output /usr/share/keyrings/winehq.gpg /tmp/winehq.key && \
    echo 'deb [arch=amd64,i386 signed-by=/usr/share/keyrings/winehq.gpg] https://dl.winehq.org/wine-builds/ubuntu noble main' > /etc/apt/sources.list.d/winehq.list && \
    apt-get update -o APT::Update::Error-Mode=any && \
    apt-get install -y --no-install-recommends winehq-stable=11.0.0.0~noble-1 wine-stable=11.0.0.0~noble-1 \
    wine-stable-amd64=11.0.0.0~noble-1 wine-stable-i386:i386=11.0.0.0~noble-1 && \
    apt-get purge -y --auto-remove gnupg && rm -rf /var/lib/apt/lists/* /tmp/winehq.key /root/.gnupg
ARG PYTHON_WINDOWS_VERSION=3.13.5
ARG PYTHON_WINDOWS_SHA256
ARG INNO_VERSION=6.7.4
ARG INNO_SHA256
RUN timeout -k 30s 180s xvfb-run -a wineboot --init && wineserver -k && \
    test "$PYTHON_WINDOWS_VERSION" = 3.13.5 && test -n "$PYTHON_WINDOWS_SHA256" && \
    curl --fail --location --retry 3 "https://www.python.org/ftp/python/${PYTHON_WINDOWS_VERSION}/python-${PYTHON_WINDOWS_VERSION}-amd64.exe" -o /tmp/python.exe && \
    echo "$PYTHON_WINDOWS_SHA256  /tmp/python.exe" | sha256sum -c - && \
    timeout -k 30s 600s xvfb-run -a wine /tmp/python.exe /quiet InstallAllUsers=0 'TargetDir=C:\Python' Include_test=0 Include_launcher=0 Include_doc=0 && \
    wineserver -k && rm /tmp/python.exe
RUN test "$INNO_VERSION" = 6.7.4 && test -n "$INNO_SHA256" && \
    curl --fail --location --retry 3 "https://github.com/jrsoftware/issrc/releases/download/is-$(echo "$INNO_VERSION" | tr . _)/innosetup-${INNO_VERSION}.exe" -o /tmp/inno.exe && \
    echo "$INNO_SHA256  /tmp/inno.exe" | sha256sum -c - && \
    timeout -k 30s 600s xvfb-run -a wine /tmp/inno.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART '/DIR=C:\InnoSetup' && \
    wineserver -k && rm /tmp/inno.exe
COPY requirements.desktop.txt /opt/locks/requirements.desktop.txt
RUN python3 -m venv /opt/linux && \
    timeout -k 30s 1800s /opt/linux/bin/python -m pip install --only-binary=:all: --no-deps -r /opt/locks/requirements.desktop.txt && \
    /opt/linux/bin/python -m pip check && \
    timeout -k 30s 1800s xvfb-run -a wine 'C:\Python\python.exe' -m pip install --only-binary=:all: --no-deps -r 'Z:\opt\locks\requirements.desktop.txt' && \
    timeout -k 30s 180s xvfb-run -a wine 'C:\Python\python.exe' -m pip check && wineserver -k

# Compilers, native ICU tools and sources exist only in this discarded stage.
FROM runtime AS icu-build
RUN apt-get update -o APT::Update::Error-Mode=any && \
    apt-get install -y --no-install-recommends build-essential gcc-mingw-w64-x86-64-win32 g++-mingw-w64-x86-64-win32 && \
    rm -rf /var/lib/apt/lists/*
COPY build-icu.sh icu-forwarder.py /opt/toolchain/
RUN sh /opt/toolchain/build-icu.sh

FROM runtime AS final

# Linux Qt and QtWebEngine runtime dependencies.
RUN apt-get update -o APT::Update::Error-Mode=any && \
    apt-get install -y --no-install-recommends \
    libpython3.12 \
    libxcomposite1 \
    libxdamage1 \
    libxrandr2 \
    libxfixes3 \
    libxtst6 \
    libxi6 \
    libxrender1 \
    libxss1 \
    libxkbfile1 \
    libxcb-xfixes0 \
    libxcb-shm0 \
    libxcb-glx0 \
    libxcb-dri3-0 \
    libgbm1 \
    libdrm2 \
    libnspr4 \
    libfontconfig1 \
    libfreetype6 \
    libglib2.0-0t64 \
    libpulse0 \
    libatk1.0-0t64 \
    libatk-bridge2.0-0t64 \
    libcups2t64 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=icu-build /opt/icu-runtime/ /opt/wine/drive_c/windows/system32/
COPY bundle-policy.py validate-toolchain.py smoke.spec /opt/toolchain/
RUN chmod -R a+rX /opt/wine
# Exercise the same prefix-copy permissions as the production --user container.
USER 65532:65532
ENV HOME=/tmp WINEPREFIX=/tmp/docver-validation
RUN cp -R /opt/wine "$WINEPREFIX" && chmod -R u+rwX "$WINEPREFIX" && \
    timeout -k 30s 180s xvfb-run -a wineboot --update && \
    timeout -k 30s 900s /opt/linux/bin/python /opt/toolchain/validate-toolchain.py && \
    timeout -k 30s 1200s xvfb-run -a wine 'C:\Python\python.exe' 'Z:\opt\toolchain\validate-toolchain.py' && \
    wineserver -k && rm -rf "$WINEPREFIX" /tmp/.cache
USER root
ENV WINEPREFIX=/opt/wine
COPY builder-entrypoint.sh /usr/local/bin/builder-entrypoint
RUN chmod 755 /usr/local/bin/builder-entrypoint
WORKDIR /tmp
ENTRYPOINT ["/usr/local/bin/builder-entrypoint"]
