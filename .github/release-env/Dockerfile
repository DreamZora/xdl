# Resolve every package from the dated Ubuntu archive, including system link inputs.
FROM ubuntu:resolute-20260927@sha256:f144425ff09be612d6d9ad965196e9cdc23dae1f42110a8a11a3e9a8198759f7
ARG SNAPSHOT
ARG GLIBC

# The minimal base image includes Ubuntu's APT signing key, not public TLS roots.
COPY ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
RUN echo 'Acquire::https::CaInfo "/etc/ssl/certs/ca-certificates.crt";' > /etc/apt/apt.conf.d/99tls \
    && printf '%s\n' \
        'Types: deb' "URIs: https://snapshot.ubuntu.com/ubuntu/$SNAPSHOT/" \
        'Suites: resolute resolute-updates resolute-security' 'Architectures: amd64' \
        'Components: main universe' 'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg' \
        > /etc/apt/sources.list.d/ubuntu.sources \
    && apt-get -o Acquire::Retries=4 update --error-on=any \
    && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=4 install -y --no-install-recommends \
        binutils bubblewrap gcc git iverilog=12.0-3 "libc6-dev=$GLIBC" lld python3 strace yosys=0.52-2 yosys-abc \
    && rm -rf /var/lib/apt/lists/*
