# syntax=docker/dockerfile:1
# Caddy with the files the browser needs to run the Linux sandbox, served at
# /sandbox/ on Open WebUI's origin (docs/linux-sandbox.md), and the preview relay:
#   bridge.mjs        what the Open WebUI tool imports into the chat page
#   unkernel/         the unkernel SDK for browsers (the npm package's dist)
#                     with the release's kernel bundle (unkernel.wasm)
#   sandbox.erofs     the distro image: unkernel's Debian + python3, git, ...
#                     (distro/sandbox), built by booting it in unkernel itself
#
# The first build takes a while: Debian packages come from snapshot.debian.org
# and are installed in an emulated boot.

ARG UNKERNEL_REF=v0.3.0-261202-b033dc7

FROM node:24-trixie AS build
ARG UNKERNEL_REF
# The release's unkernel.wasm (its SHA-256 as GitHub reports it); the npm
# package of the same version ships the same file, checked against it too.
ARG UNKERNEL_WASM_SHA256=afc466ff6a95373c20806ca3f78def37481f80556c396cddfec0cf6cd9e80fae
ARG ZIG_VERSION=0.16.0
ARG ZIG_SHA256=70e49664a74374b48b51e6f3fdfbf437f6395d42509050588bd49abe52ba3d00

RUN apt-get update \
 && apt-get install -y --no-install-recommends zstd gpgv xz-utils python3 \
 && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o /tmp/zig.tar.xz "https://ziglang.org/download/$ZIG_VERSION/zig-x86_64-linux-$ZIG_VERSION.tar.xz" \
 && echo "$ZIG_SHA256  /tmp/zig.tar.xz" | sha256sum -c - \
 && mkdir /opt/zig && tar -xJf /tmp/zig.tar.xz -C /opt/zig --strip-components=1 \
 && ln -s /opt/zig/zig /usr/local/bin/zig && rm /tmp/zig.tar.xz

# The SDK: unkernel's npm package of this release. Only the browser entry,
# its chunks and the kernel (no Node entry, no GL/Vulkan renderers).
RUN mkdir -p /pkg /out/unkernel/_chunks && cd /pkg \
 && npm pack --silent "unkernel@${UNKERNEL_REF#v}" \
 && tar -xzf unkernel-*.tgz \
 && echo "$UNKERNEL_WASM_SHA256  package/dist/unkernel.wasm" | sha256sum -c - \
 && cp package/dist/web.mjs package/dist/unkernel.wasm package/LICENSE package/THIRD-PARTY.md /out/unkernel/ \
 && cp package/dist/_chunks/core.mjs package/dist/_chunks/client.mjs package/dist/_chunks/vk-host.mjs \
       package/dist/_chunks/vk-shader.mjs /out/unkernel/_chunks/

# The distro image, from an unkernel checkout of the same release.
RUN git clone --depth 1 --branch "$UNKERNEL_REF" https://github.com/pithings/unkernel /src
WORKDIR /src
# Fedora's koji no longer serves the signed xwayland-satellite RPM that this
# release pins (the Debian build fetches it); use the unsigned one, as
# unkernel's main branch does (same URL and SHA-256 as main).
RUN sed -i \
    -e 's#^XWS_URL=.*#XWS_URL="https://kojipkgs.fedoraproject.org/packages/xwayland-satellite/0.8.3/1.fc43/aarch64/$XWS_RPM"#' \
    -e 's#^XWS_SHA256=e721c1efd1dee42f25763c3a132fc8d063cc3ae41c9ad6208683b30a19efb986$#XWS_SHA256=0ddf1e8d5071d54d3edc407a5d9f855a784625c46b6ba7a74f8062f8ac7cf0ea#' \
    guest/distro/debian/pins.sh \
 && grep -E '^XWS_(URL|SHA256)=' guest/distro/debian/pins.sh
RUN mkdir -p /kw/base && cp /out/unkernel/unkernel.wasm /kw/base/unkernel.wasm
ENV KW_BASE_OUT=/kw/base KW_DISTRO_FORMATS=erofs
COPY distro/sandbox guest/distro/sandbox
RUN guest/build.sh distro sandbox \
 && cp vendor/build/distro/sandbox.erofs /out/ \
 && ls -l /out /out/unkernel

FROM caddy:2
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /out /srv/sandbox
COPY www/ /srv/sandbox/
# The preview origins' relay (Caddyfile, PREVIEW_SITE_ADDRESS).
COPY preview/ /srv/preview/
# Kubernetes: no root, no privileged ports. Plain HTTP on 8080 (/sandbox/) and 8081 (previews); the
# gateway terminates TLS. Caddy keeps its state in /data and /config (XDG_*_HOME of the base image),
# emptyDir volumes in the cluster. The other services by their Service names
# (apps/ki-app-openweb-ui/templates/linux-sandbox.yaml in the deployment repository).
ENV SITE_ADDRESS=:8080 \
    PREVIEW_SITE_ADDRESS=:8081 \
    OPEN_WEBUI_UPSTREAM=open-webui:80 \
    SANDBOX_WISP_UPSTREAM=sandbox-wisp:8080 \
    SANDBOX_PKG_UPSTREAM=sandbox-pkgproxy:8080
RUN mkdir -p /data /config && chown -R 1001:1001 /data /config
USER 1001:1001
EXPOSE 8080 8081
