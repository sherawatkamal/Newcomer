# The machine a newcomer starts from. Anything preinstalled here can hide a gap
# in a README, so keep the list short and keep CLAUDE.md in step with it.
FROM buildpack-deps:trixie@sha256:9ee2912b56201d736f585ef31f2ded84cd003b072c500d771d754d02c7f66dcc

ENV MISE_DATA_DIR=/opt/mise MISE_INSTALL_PATH=/usr/local/bin/mise
RUN curl -fsSL https://mise.run | MISE_VERSION=v2026.12.16 sh

# Fixed paths instead of mise's shims: shims would silently switch versions
# based on config files in the repo, which most newcomers' machines don't do.
RUN mise install node@26.15.1 python@3.14 \
 && ln -s "$(mise where node@26.15.1)" /opt/node \
 && ln -s "$(mise where python@3.14)" /opt/python \
 && rm -rf /root/.cache
ENV PATH=/opt/node/bin:/opt/python/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

RUN mkdir -p /work/repo && node --version && npm --version && python3 --version && pip --version
WORKDIR /work/repo
