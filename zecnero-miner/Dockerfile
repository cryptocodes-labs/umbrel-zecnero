# Zecnero Miner — xmrig-zecnero uit de broncode, met een bewaker en dashboard.
#
# De miner is code van één anonieme ontwikkelaar, zonder externe controle. We
# nemen daarom geen kant-en-klaar programma van de downloadsite, maar bouwen
# zelf uit de openbare broncode op één vaste commit. Dat is dezelfde commit die
# het officiële BUILD-INFO.txt van mainnet-v1.0.0 noemt; de bouwstraat (CI)
# controleert de handtekening daaronder met de release-sleutel.
#
# Eén image, drie containers (zie docker-compose.yml): 'web', 'miner' en 'node'.

# De eigen node en de brug voor de solo-stand (zecnerod en zecnero-bridge).
# Die worden apart gebouwd uit de broncode (zecnero-node/Dockerfile, ook met
# herkomstcontrole) omdat dat ruim een uur duurt. Hier worden ze alleen
# overgenomen, vastgezet op digest.
ARG NODE_BIN=ghcr.io/cryptocodes-labs/zecnero-node-bin:1.0.0-1@sha256:c7e80980068c2ae92713910b55eb345b6d83b7b5af1972ba894f6f247d8da40f
FROM ${NODE_BIN} AS nodebin

# Basis op vaste vingerafdruk: een vervangen 'trixie'-tag komt er niet in.
FROM debian:trixie@sha256:9c6e381421d0f48d1b8133e573f33c185ee16cbf505eda9c4a8a4791b25ea8a6 AS build
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential cmake git ca-certificates libuv1-dev libssl-dev libhwloc-dev \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /src
ARG XMRIG_REPO=https://gitlab.com/zecnero/xmrig-zecnero.git
ARG XMRIG_REF=c0c92364c96a261e087752a66787feb4445cf0e1
# Precies deze commit, en nakijken dat we die ook echt hebben.
RUN git init -q . \
 && git remote add origin "$XMRIG_REPO" \
 && git fetch -q --depth 1 origin "$XMRIG_REF" \
 && git checkout -q FETCH_HEAD \
 && test "$(git rev-parse HEAD)" = "$XMRIG_REF"
# Geen dev fee: de bron moet zelf op 0 staan (standaard én minimum), en het
# algoritme van Zecnero moet erin zitten. Anders geen image.
RUN grep -Eq 'kDefaultDonateLevel[[:space:]]*=[[:space:]]*0;' src/donate.h \
 && grep -Eq 'kMinimumDonateLevel[[:space:]]*=[[:space:]]*0;' src/donate.h \
 && grep -q '"rx/zecnero2"' src/base/crypto/Algorithm.cpp
# Zonder GPU-onderdelen, zonder MSR-aanpassing (die vraagt beheerrechten op de
# host) en zonder het uitlezen van moederbordgegevens. Geen -march=native: het
# image moet op elke amd64-machine draaien.
RUN cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
      -DWITH_OPENCL=OFF -DWITH_CUDA=OFF -DWITH_MSR=OFF -DWITH_DMI=OFF \
      -DWITH_ZECNERO_TESTS=OFF -DWITH_EMBEDDED_CONFIG=OFF \
 && cmake --build build -j"$(nproc)" \
 && test -x build/xmrig-zecnero \
 && strip build/xmrig-zecnero \
 # Alleen de versie opvragen: hier wordt nooit gerekend of verbonden.
 && build/xmrig-zecnero --version | tee /src/version.txt \
 && grep -q 'XMRig 6\.26\.0-zmr' /src/version.txt

FROM debian:trixie@sha256:9c6e381421d0f48d1b8133e573f33c185ee16cbf505eda9c4a8a4791b25ea8a6
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 ca-certificates libuv1t64 libssl3t64 libhwloc15 libstdc++6 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /src/build/xmrig-zecnero /usr/local/bin/xmrig-zecnero
COPY --from=nodebin /zecnerod /zecnero-bridge /usr/local/bin/
COPY --from=nodebin /BRONNEN.txt /usr/local/share/zecnero-node-bronnen.txt
COPY app/ /app/
# Nakijken dat alles laadt, als gewone gebruiker en zonder iets te starten.
RUN chmod 0755 /usr/local/bin/xmrig-zecnero /usr/local/bin/zecnerod /usr/local/bin/zecnero-bridge \
 && /usr/local/bin/xmrig-zecnero --version >/dev/null \
 && /usr/local/bin/zecnerod --version >/dev/null \
 && /usr/local/bin/zecnero-bridge --version >/dev/null \
 && python3 -I -m compileall -q /app \
 && test ! -e /app/config.json && test ! -e /usr/local/bin/config.json
ENV HOME=/tmp
# Nooit als root: alle containers draaien als gewone gebruiker 1000.
USER 1000:1000
WORKDIR /tmp
EXPOSE 3838
STOPSIGNAL SIGTERM
# -I: geen PYTHON*-variabelen en geen eigen paden uit de omgeving; -u: direct
# schrijven. De containers 'miner' en 'node' starten /app/minerd.py en
# /app/noded.py (zie docker-compose.yml).
CMD ["python3", "-I", "-u", "/app/server.py"]
