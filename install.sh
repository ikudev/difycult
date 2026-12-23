#!/usr/bin/env sh
set -eu

REPO_SLUG="ikudev/difycult"
REPO_URL="https://github.com/ikudev/difycult.git"
PYPI_PACKAGE="difycult"

CLI_ONLY=0
SKILLS_ONLY=0
NO_INSTALL_UV=0
ASSUME_YES=0
VERSION=""
FROM_SOURCE=""
AGENT_ARGS=""
SKILL_ARGS=""

usage() {
    cat <<'EOF'
Install difycult CLI and agent skills.

Usage:
  install.sh [options]

Options:
  --cli-only             Install only the difycult CLI (skip agent skills)
  --skills-only          Install only agent skills (skip difycult CLI)
  --version <ref>        Install from a git tag, branch, or commit instead of PyPI (e.g. v0.1.0)
  --from-source <spec>   Override package spec for `uv tool install` (e.g. ., wheel path, or difycult==0.3.1)
  --agent <name>         Forward `--agent <name>` to `npx skills add` (repeatable)
  --skill <name>         Forward `--skill <name>` to `npx skills add` (repeatable)
  -y, --yes              Pass `-y` to `npx skills add` for non-interactive install
  --no-install-uv        Do not auto-install uv if missing
  -h, --help             Show this help message and exit
EOF
}

require_value() {
    if [ "$#" -lt 2 ] || [ -z "$2" ]; then
        echo "[ERROR] Option $1 requires a value." >&2
        exit 1
    fi
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --cli-only)
            CLI_ONLY=1
            shift
            ;;
        --skills-only)
            SKILLS_ONLY=1
            shift
            ;;
        --version)
            require_value "$@"
            VERSION="$2"
            shift 2
            ;;
        --from-source)
            require_value "$@"
            FROM_SOURCE="$2"
            shift 2
            ;;
        --agent)
            require_value "$@"
            AGENT_ARGS="$AGENT_ARGS --agent $2"
            shift 2
            ;;
        --skill)
            require_value "$@"
            SKILL_ARGS="$SKILL_ARGS --skill $2"
            shift 2
            ;;
        -y|--yes)
            ASSUME_YES=1
            shift
            ;;
        --no-install-uv)
            NO_INSTALL_UV=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "[ERROR] Unknown option: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

if [ "$CLI_ONLY" -eq 1 ] && [ "$SKILLS_ONLY" -eq 1 ]; then
    echo "[ERROR] --cli-only and --skills-only cannot be used together." >&2
    exit 1
fi

find_uv() {
    if command -v uv >/dev/null 2>&1; then
        command -v uv
        return 0
    fi
    for candidate in "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
        if [ -x "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

install_cli() {
    UV_BIN=""
    if ! UV_BIN=$(find_uv); then
        if [ "$NO_INSTALL_UV" -eq 1 ]; then
            echo "[ERROR] 'uv' is not installed and --no-install-uv was set." >&2
            echo "Install uv first: https://docs.astral.sh/uv/getting-started/installation/" >&2
            exit 1
        fi
        echo "==> Installing uv..."
        if command -v curl >/dev/null 2>&1; then
            curl -LsSf https://astral.sh/uv/install.sh | sh
        elif command -v wget >/dev/null 2>&1; then
            wget -qO- https://astral.sh/uv/install.sh | sh
        else
            echo "[ERROR] Neither curl nor wget is available to install uv." >&2
            exit 1
        fi
        UV_BIN=$(find_uv) || {
            echo "[ERROR] uv installation finished, but 'uv' was not found on PATH." >&2
            exit 1
        }
    fi

    if [ -n "$FROM_SOURCE" ]; then
        PKG_SPEC="$FROM_SOURCE"
    elif [ -n "$VERSION" ]; then
        PKG_SPEC="git+${REPO_URL}@${VERSION}"
    else
        PKG_SPEC="$PYPI_PACKAGE"
    fi

    echo "==> Installing difycult CLI from ${PKG_SPEC}..."
    "$UV_BIN" tool install --upgrade --force "$PKG_SPEC"

    TOOL_BIN_DIR=$("$UV_BIN" tool dir --bin 2>/dev/null || printf '%s/.local/bin' "$HOME")
    DIFYCULT_BIN=""
    if command -v difycult >/dev/null 2>&1; then
        DIFYCULT_BIN=$(command -v difycult)
    elif [ -x "${TOOL_BIN_DIR}/difycult" ]; then
        DIFYCULT_BIN="${TOOL_BIN_DIR}/difycult"
    fi

    if [ -n "$DIFYCULT_BIN" ]; then
        echo "==> Installed $("$DIFYCULT_BIN" --version)"
        if ! command -v difycult >/dev/null 2>&1; then
            echo "[NOTE] Add ${TOOL_BIN_DIR} to your PATH to invoke 'difycult' directly."
        fi
    fi
}

install_skills() {
    if ! command -v npx >/dev/null 2>&1; then
        if [ "$SKILLS_ONLY" -eq 1 ]; then
            echo "[ERROR] 'npx' (Node.js) is required to install agent skills." >&2
            exit 1
        fi
        echo "[WARN] 'npx' not found; skipping agent skills installation." >&2
        echo "       Install Node.js, then run: npx skills add ${REPO_SLUG}" >&2
        return 0
    fi

    echo "==> Installing difycult agent skills from ${REPO_SLUG}..."
    set -- --yes skills add "$REPO_SLUG"
    if [ "$ASSUME_YES" -eq 1 ]; then
        set -- "$@" -y
    fi
    # Split space-separated --agent / --skill pairs safely when specified.
    if [ -n "$AGENT_ARGS" ]; then
        # shellcheck disable=SC2086
        set -- "$@" $AGENT_ARGS
    fi
    if [ -n "$SKILL_ARGS" ]; then
        # shellcheck disable=SC2086
        set -- "$@" $SKILL_ARGS
    fi

    if [ ! -t 0 ] && [ "$ASSUME_YES" -eq 0 ] && [ -r /dev/tty ]; then
        npx "$@" </dev/tty
    else
        npx "$@"
    fi
}

prompt_install_skills() {
    if [ "$SKILLS_ONLY" -eq 1 ] || [ "$ASSUME_YES" -eq 1 ] || [ -n "$AGENT_ARGS" ] || [ -n "$SKILL_ARGS" ]; then
        return 0
    fi

    if [ -t 0 ]; then
        TTY_DEV=""
    elif [ -r /dev/tty ]; then
        TTY_DEV="/dev/tty"
    else
        return 0
    fi

    while true; do
        printf 'Also install difycult agent skills via npx skills? [Y/n] '
        if [ -n "$TTY_DEV" ]; then
            IFS= read -r REPLY < "$TTY_DEV" || REPLY=""
        else
            IFS= read -r REPLY || REPLY=""
        fi
        case "$REPLY" in
            ""|y|Y|yes|YES|Yes)
                return 0
                ;;
            n|N|no|NO|No)
                echo "==> Skipping agent skills. You can install them later with: npx skills add ${REPO_SLUG}"
                return 1
                ;;
            *)
                echo "Please answer y or n."
                ;;
        esac
    done
}

if [ "$SKILLS_ONLY" -eq 0 ]; then
    install_cli
fi

if [ "$CLI_ONLY" -eq 0 ] && prompt_install_skills; then
    install_skills
fi

echo "[SUCCESS] difycult installation complete."
