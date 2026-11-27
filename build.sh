#!/bin/sh
set -eu

if [ "$#" -gt 1 ] || { [ "$#" -eq 1 ] && [ "$1" != "--av2" ]; }; then
    echo "Usage: ./build.sh [--av2]" >&2
    exit 2
fi

cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
mkdir -p .build
if ! mkdir .build/lock 2>/dev/null; then
    echo "Another build is running, or .build/lock remains from an interrupted build." >&2
    exit 1
fi
trap 'rmdir .build/lock' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

checkout() {
    if [ ! -d "$1" ]; then
        git clone --quiet --depth 1 --branch "$2" --config advice.detachedHead=false \
            "$3" "$1"
    fi
    if [ "$(git -C "$1" rev-parse HEAD)" != "$4" ] ||
        [ -n "$(git -C "$1" status --porcelain --untracked-files=no)" ]; then
        echo "Unexpected revision or tracked changes in $1." >&2
        exit 1
    fi
}

build_codec() {
    codec=$1
    tag=$2
    commit=$3
    shift 3
    source=".build/$codec"
    object=".build/obj-$codec"

    checkout "$source" "$tag" "https://github.com/fraunhoferhhi/$codec.git" "$commit"

    cmake -S "$source" -B "$object" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF "$@"
    cmake --build "$object" --config Release --target "${codec}app" --parallel "${BUILD_JOBS:-4}"
}

build_codec vvenc v1.14.0 9428ea8636ae7f443ecde89999d16b2dfc421524 \
    -DVVENC_ENABLE_WERROR=OFF -DVVENC_ENABLE_THIRDPARTY_JSON=OFF
build_codec vvdec v3.3.0 fa9cc9ddea5fa714641cc24b5904b69512f7e218 \
    -DVVDEC_ENABLE_WERROR=OFF -DVVDEC_INSTALL_VVDECAPP=ON

if [ "$#" -eq 1 ]; then
    checkout .build/avm v1.0.0 https://github.com/AOMediaCodec/avm.git \
        966a7d7cd6fcf60360caf5dc413b2aeeb65e144d
    cmake -S .build/avm -B .build/obj-avm -DCMAKE_BUILD_TYPE=Release \
        -DENABLE_TESTS=OFF -DENABLE_DOCS=OFF -DENABLE_EXAMPLES=ON
    cmake --build .build/obj-avm --config Release --target avmenc avmdec \
        --parallel "${BUILD_JOBS:-4}"
fi
