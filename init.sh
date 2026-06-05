#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

PYTHON=${PYTHON:-python3}

if ! command -v "$PYTHON" &> /dev/null; then
    echo "Error: $PYTHON is not installed. Please install Python 3.8+ first." >&2
    exit 1
fi

# --- Virtualenv ---
if [ ! -d ".venv" ]; then
    echo "==> Creating virtual environment in .venv/"
    "$PYTHON" -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate

echo "==> Upgrading pip"
pip install --upgrade pip > /dev/null

echo "==> Installing dependencies"
pip install -r requirements.txt

echo "==> Marking sync.py executable"
chmod +x sync.py

# --- Interactive .env ---
if [ -f ".env" ]; then
    ENV_SOURCE=".env"
    echo "==> Found existing .env, using its values as defaults"
else
    ENV_SOURCE=".env.example"
    if [ ! -f "$ENV_SOURCE" ]; then
        echo "Error: $ENV_SOURCE not found, cannot bootstrap .env" >&2
        exit 1
    fi
    echo "==> No .env found, creating one interactively"
fi

get_value() {
    local key="$1"
    grep -E "^${key}=" "$ENV_SOURCE" 2>/dev/null | head -n1 | cut -d= -f2- \
        | sed -e 's/^["'\'']//' -e 's/["'\'']$//' || true
}

prompt_for() {
    local key="$1"
    local text="$2"
    local fallback="$3"
    local current
    current=$(get_value "$key")
    local shown="${current:-$fallback}"
    local input
    if [ -n "$shown" ]; then
        read -r -p "$text [$shown]: " input
    else
        read -r -p "$text: " input
    fi
    if [ -z "$input" ]; then
        input="$shown"
    fi
    printf '%s' "$input"
}

echo ""
echo "Configuring .env (press Enter to accept the default):"
echo ""

NOTION_TOKEN=$(prompt_for "NOTION_TOKEN" "Notion integration token (secret_xxx...)" "")
LOCAL_KB_DIR=$(prompt_for "LOCAL_KB_DIR" "Local KB directory (absolute path)" "$HOME/Documents/notion_kb")
CHECK_PAST_HOURS=$(prompt_for "CHECK_PAST_HOURS" "Look-back window in hours" "24")
SEARCH_PAGE_SIZE=$(prompt_for "SEARCH_PAGE_SIZE" "Pages per /v1/search request (1-100)" "100")
INCLUDE_DATABASE_ROWS=$(prompt_for "INCLUDE_DATABASE_ROWS" "Also sync database row pages (true/false)" "false")

# --- AnythingLLM setup (optional) ---
echo ""
read -r -p "Enable AnythingLLM incremental sync? [y/N]: " ANYTHINGLLM_YN
ANYTHINGLLM_YN="${ANYTHINGLLM_YN:-N}"
if [[ "$ANYTHINGLLM_YN" =~ ^[Yy]$ ]]; then
    ANYTHINGLLM_ENABLED="true"
    KEY_DEFAULT=$(get_value "ANYTHINGLLM_API_KEY")
    ANYTHINGLLM_API_KEY=""
    while [ -z "$ANYTHINGLLM_API_KEY" ]; do
        if [ -n "$KEY_DEFAULT" ]; then
            read -r -p "AnythingLLM API key (sk-...) [$KEY_DEFAULT]: " ANYTHINGLLM_API_KEY
            ANYTHINGLLM_API_KEY="${ANYTHINGLLM_API_KEY:-$KEY_DEFAULT}"
        else
            read -r -p "AnythingLLM API key (sk-...): " ANYTHINGLLM_API_KEY
        fi
        if [ -z "$ANYTHINGLLM_API_KEY" ]; then
            echo "  (API key is required to enable AnythingLLM sync; press Ctrl-C to abort)" >&2
        fi
    done
else
    ANYTHINGLLM_ENABLED="false"
    ANYTHINGLLM_API_KEY=$(prompt_for "ANYTHINGLLM_API_KEY" "AnythingLLM API key (leave blank to skip)" "")
fi
ANYTHINGLLM_BASE_URL=$(prompt_for "ANYTHINGLLM_BASE_URL" "AnythingLLM API base URL" "http://localhost:3001/api/v1")
ANYTHINGLLM_WORKSPACE=$(prompt_for "ANYTHINGLLM_WORKSPACE" "AnythingLLM workspace slug" "notion-sync")
UPDATES_DIR=$(prompt_for "UPDATES_DIR" "Directory for daily update logs" "updates")

# Image-localization: defaults only, no prompt (rarely needs changing)
LOCALIZE_IMAGES_DEFAULT=$(get_value "LOCALIZE_IMAGES")
LOCALIZE_IMAGES="${LOCALIZE_IMAGES_DEFAULT:-true}"
IMAGES_DIR_DEFAULT=$(get_value "IMAGES_DIR")
IMAGES_DIR="${IMAGES_DIR_DEFAULT:-assets}"

# Expand a leading ~ in LOCAL_KB_DIR so the Python side gets an absolute path
case "$LOCAL_KB_DIR" in
    "~"|"~/"*) LOCAL_KB_DIR="${LOCAL_KB_DIR/#\~/$HOME}" ;;
esac

printf 'NOTION_TOKEN=%s\nLOCAL_KB_DIR=%s\nCHECK_PAST_HOURS=%s\nSEARCH_PAGE_SIZE=%s\nINCLUDE_DATABASE_ROWS=%s\nLOCALIZE_IMAGES=%s\nIMAGES_DIR=%s\nANYTHINGLLM_ENABLED=%s\nANYTHINGLLM_API_KEY=%s\nANYTHINGLLM_BASE_URL=%s\nANYTHINGLLM_WORKSPACE=%s\nUPDATES_DIR=%s\n' \
    "$NOTION_TOKEN" "$LOCAL_KB_DIR" "$CHECK_PAST_HOURS" "$SEARCH_PAGE_SIZE" "$INCLUDE_DATABASE_ROWS" \
    "$LOCALIZE_IMAGES" "$IMAGES_DIR" \
    "$ANYTHINGLLM_ENABLED" "$ANYTHINGLLM_API_KEY" "$ANYTHINGLLM_BASE_URL" "$ANYTHINGLLM_WORKSPACE" "$UPDATES_DIR" \
    > .env

echo ""
echo "==> Wrote .env:"
sed 's/^/    /' .env

# --- Warnings ---
echo ""
WARN=0
if [ -z "$NOTION_TOKEN" ] || [ "$NOTION_TOKEN" = "your_secret_token_here" ]; then
    echo "  ! NOTION_TOKEN is empty or unset — sync.py will not authenticate until you fix it." >&2
    WARN=1
fi
if [ ! -d "$LOCAL_KB_DIR" ]; then
    echo "  ! LOCAL_KB_DIR ($LOCAL_KB_DIR) does not exist yet. Create it and unzip your Notion export into it before running sync.py." >&2
    WARN=1
fi
if [ "$ANYTHINGLLM_ENABLED" = "true" ] && [ -z "$ANYTHINGLLM_API_KEY" ]; then
    echo "  ! ANYTHINGLLM_ENABLED is true but ANYTHINGLLM_API_KEY is empty — push will be skipped until you fix it." >&2
    WARN=1
fi

cat <<EOF

========================================
 Initialization complete
========================================

Next steps:
EOF

if [ "$WARN" -eq 1 ]; then
    echo "  1. Address the warnings above (edit .env, create the KB directory, ...)."
    echo "  2. Activate the virtual environment:"
    echo "       source .venv/bin/activate"
    echo "  3. Run a sync:"
    echo "       ./sync.py"
    if [ "$ANYTHINGLLM_ENABLED" = "true" ]; then
        echo "  4. (AnythingLLM enabled) to retry any failed pushes later, run:"
        echo "       python anythingllm.py"
    fi
else
    echo "  1. Activate the virtual environment:"
    echo "       source .venv/bin/activate"
    echo "  2. Run a sync:"
    echo "       ./sync.py"
    if [ "$ANYTHINGLLM_ENABLED" = "true" ]; then
        echo "  3. (AnythingLLM enabled) pending pushes can be re-run with:"
        echo "       python anythingllm.py"
    fi
fi
