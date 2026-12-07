#!/usr/bin/env bash
# Build the exact EvalScope environment the accuracy adapter verifies.
#
# The platform runs `<command> --version` and requires exactly `evalscope 0.0.0_dev`,
# then checks `git -C $UNIFORM_ACCURACY_EVALSCOPE_SOURCE rev-parse HEAD` against the
# audit commit. A PyPI release (e.g. 1.15.0) therefore cannot be used.
#
# Never install into /tmp: it is wiped on reboot and accuracy breaks again.
set -euo pipefail

PIN_COMMIT=ccb9019ff56fd7dcc8602f4d17b706b31228edca
SOURCE_DIR="${EVALSCOPE_SOURCE_DIR:-$HOME/Downloads/evalscope}"
VENV_DIR="${EVALSCOPE_VENV_DIR:-$HOME/evalscope-pinned-venv}"
INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"

if [ ! -d "$SOURCE_DIR/.git" ]; then
  echo "missing EvalScope checkout: $SOURCE_DIR" >&2
  echo "copy or clone the audited source tree first, then re-run." >&2
  exit 1
fi

actual="$(git -C "$SOURCE_DIR" rev-parse HEAD)"
if [ "$actual" != "$PIN_COMMIT" ]; then
  echo "EvalScope checkout is $actual, expected $PIN_COMMIT" >&2
  exit 1
fi
if [ -n "$(git -C "$SOURCE_DIR" status --porcelain)" ]; then
  echo "EvalScope checkout is dirty; commit or stash changes first" >&2
  exit 1
fi

python3.12 -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" install -U pip
"$VENV_DIR/bin/pip" install --resume-retries 30 --timeout 120 -i "$INDEX_URL" "$SOURCE_DIR"

version="$("$VENV_DIR/bin/evalscope" --version)"
if [ "$version" != "evalscope 0.0.0_dev" ]; then
  echo "unexpected EvalScope version: $version" >&2
  exit 1
fi
"$VENV_DIR/bin/evalscope" eval --help >/dev/null

cat <<EOF
EvalScope ready: $VENV_DIR/bin/evalscope ($version)

Add to the systemd drop-in, then daemon-reload and restart:
  Environment=UNIFORM_ACCURACY_EVALSCOPE_COMMAND=$VENV_DIR/bin/evalscope
  Environment=UNIFORM_ACCURACY_EVALSCOPE_SOURCE=$SOURCE_DIR
EOF
