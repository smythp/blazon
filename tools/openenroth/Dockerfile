FROM ubuntu:26.04@sha256:678c6550cc43645e08669028bc177f50be4e7c5b8cca677067b1914d4afc7a03

ARG DEBIAN_FRONTEND=noninteractive
ARG OPENENROTH_COMMIT=5bbced0851d8c70f0bdbd951a9149b95d201cfc4

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        cmake \
        g++ \
        gcc \
        git \
        libdw-dev \
        libdwarf-dev \
        libelf-dev \
        libgl-dev \
        libglu1-mesa-dev \
        libgl1-mesa-dri \
        imagemagick \
        mold \
        ninja-build \
        time \
        xauth \
        xvfb \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/openenroth

RUN git init \
    && git remote add origin https://github.com/OpenEnroth/OpenEnroth.git \
    && git fetch --depth 1 origin "${OPENENROTH_COMMIT}" \
    && git checkout --detach FETCH_HEAD \
    && git submodule update --init --recursive --depth 1

RUN gcc --version \
    && cmake --version \
    && cmake -S . -B build -G Ninja \
        -DCMAKE_BUILD_TYPE=RelWithDebInfo \
        -DOE_BUILD_TESTS=OFF \
        -DOE_BUILD_TOOLS=OFF \
        -DOE_CHECK_STYLE=OFF \
        -DOE_CHECK_LUA_STYLE=OFF \
        -DOE_DISTRIBUTION_BUILD=ON \
    && /usr/bin/time -f '%e' -o /opt/openenroth/build-seconds.txt \
        cmake --build build --target OpenEnroth --parallel 4

ENV HOME=/var/lib/openenroth \
    LIBGL_ALWAYS_SOFTWARE=1 \
    OPENENROTH_MM7_PATH=/mm7 \
    SDL_AUDIODRIVER=dummy

RUN mkdir -p "${HOME}/.openenroth" \
    && printf '[window]\nmode = windowed\n' > "${HOME}/.openenroth/openenroth.ini"

CMD ["sh", "-c", "xvfb-run -a -s '-screen 0 1280x720x24' /opt/openenroth/build/src/Bin/OpenEnroth/OpenEnroth"]
