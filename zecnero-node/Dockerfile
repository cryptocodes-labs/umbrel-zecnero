# Zecnero-node (zecnerod) en -brug (zecnero-bridge) uit de broncode, voor de
# solo-stand van Zecnero Miner.
#
# Net als de miner is dit code van één anonieme ontwikkelaar, zonder externe
# controle. We nemen dus geen kant-en-klaar programma van de downloadsite, maar
# bouwen zelf uit de openbare broncode op de commits die het ondertekende
# BUILD-INFO.txt van mainnet-v1.0.0 noemt. De bouwstraat controleert die
# handtekening (zecnero-miner/ci/herkomst.sh).
#
# Het resultaat is een image met alleen de twee programma's. Het image van de
# app (zecnero-miner/Dockerfile) kopieert ze eruit, vastgezet op digest. Hier
# wordt nooit iets gestart behalve --version: geen netwerk, geen rekenwerk.

# Basis op vaste vingerafdruk, dezelfde als in docker/Dockerfile van zecnerod.
FROM rust:1.91.0-trixie@sha256:a0dba1c1b2c90585fc44421b55ddf8063323760dc644ba1d35f5b389ad3e8e14 AS build
SHELL ["/bin/bash", "-eo", "pipefail", "-c"]
RUN apt-get update && apt-get install -y --no-install-recommends \
      libclang-dev=1:19.0-* protobuf-compiler=3.21.12-* cmake git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
ENV CARGO_INCREMENTAL=0 CARGO_TERM_COLOR=never CARGO_NET_RETRY=5
RUN mkdir -p /out

# --- de node --------------------------------------------------------------
ARG ZECNEROD_REPO=https://gitlab.com/zecnero/zecnerod.git
ARG ZECNEROD_REF=e5301a84218ff293fc4a1b89056e58bb61963d7c
WORKDIR /src/zecnerod
# Precies deze commit, en nakijken dat we die ook echt hebben.
RUN git init -q . \
 && git remote add origin "$ZECNEROD_REPO" \
 && git fetch -q --depth 1 origin "$ZECNEROD_REF" \
 && git checkout -q FETCH_HEAD \
 && test "$(git rev-parse HEAD)" = "$ZECNEROD_REF"
# Geen ingebouwde miner: die zit niet in de standaardonderdelen en wij zetten
# hem ook niet aan. Anders geen image.
RUN grep -q '^default = \["default-release-binaries"\]' zebrad/Cargo.toml \
 && grep -q '^internal-miner = \[' zebrad/Cargo.toml \
 && ! grep -E '^default-release-binaries = ' zebrad/Cargo.toml | grep -q 'internal-miner'
# Het recept uit docker/Dockerfile van zecnerod, plus 'mainnet-release': dat
# weigert te bouwen zolang een mainnet-gegeven nog een plaatshouder is.
# Bouwen, het programma eruit halen en de bouwmap weggooien in één stap: de
# bouwmap van zecnerod is vele gigabytes.
RUN RUSTFLAGS="--remap-path-prefix=/src=/build --remap-path-prefix=/usr/local/cargo=/cargo" \
    cargo build --locked --release --features "default-release-binaries mainnet-release" \
      --package zebrad --bin zecnerod \
 && install -m 0755 target/release/zecnerod /out/zecnerod \
 && strip /out/zecnerod \
 && rm -rf target

# --- de brug --------------------------------------------------------------
ARG BRIDGE_REPO=https://gitlab.com/zecnero/zecnero-bridge.git
ARG BRIDGE_REF=5d6a69a121c1e87a803c74cf307b69395f9a666a
WORKDIR /src/bridge
RUN git init -q . \
 && git remote add origin "$BRIDGE_REPO" \
 && git fetch -q --depth 1 origin "$BRIDGE_REF" \
 && git checkout -q FETCH_HEAD \
 && test "$(git rev-parse HEAD)" = "$BRIDGE_REF"
RUN RUSTFLAGS="--remap-path-prefix=/src=/build --remap-path-prefix=/usr/local/cargo=/cargo" \
    cargo build --locked --release \
 && install -m 0755 target/release/zecnero-bridge /out/zecnero-bridge \
 && strip /out/zecnero-bridge \
 && rm -rf target

# Alleen de versies opvragen: hier wordt nooit verbonden of gerekend.
RUN /out/zecnerod --version | tee /out/zecnerod.version \
 && grep -Eq '1\.0\.0' /out/zecnerod.version \
 && /out/zecnero-bridge --version | tee /out/zecnero-bridge.version \
 && grep -Eq '^zecnero-bridge 0\.2\.0' /out/zecnero-bridge.version \
 && printf 'zecnerod %s\nzecnero-bridge %s\n' "$ZECNEROD_REF" "$BRIDGE_REF" > /out/BRONNEN.txt \
 && sha256sum /out/zecnerod /out/zecnero-bridge | tee -a /out/BRONNEN.txt

# Alleen de programma's, de versies en de commits. Geen besturingssysteem.
FROM scratch
LABEL org.opencontainers.image.source="https://github.com/cryptocodes-labs/umbrel-zecnero" \
      org.opencontainers.image.description="zecnerod en zecnero-bridge, zelf gebouwd uit de broncode voor Zecnero Miner"
COPY --from=build /out/ /
