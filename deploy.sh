#!/usr/bin/env bash
set -euo pipefail

# SCRIPT_DIR is the directory where this script resides
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ANSI Color Codes
CYAN='\033[0;36m'
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
RESET='\033[0m'

# Default parameter values
SCRIPT_PATH="src/run_robot.py"
ROBOT_IDS=($(seq 1 10))
HUB_NAME_PREFIX="Held-"
SEQUENTIAL=false

# Usage display
usage() {
    cat <<EOF
Usage: $(basename "$0") [OPTIONS]

Options:
    -s, --script-path <path>       Script path to deploy (default: src/run_robot.py)
    -r, --robot-ids <ids>          Comma-separated list or range of robot IDs (default: 1..10, e.g. "1,2,3" or "1 2 3")
    -p, --hub-name-prefix <prefix> Hub name prefix (default: Held-)
        --sequential               Deploy to hubs one at a time instead of in parallel
    -h, --help                     Show this help message
EOF
    exit 0
}

# Parse command line options
while [[ $# -gt 0 ]]; do
    case "$1" in
        -s|--script-path|-ScriptPath)
            SCRIPT_PATH="$2"
            shift 2
            ;;
        -r|--robot-ids|-RobotIds)
            # Support comma-separated "1,2,3", space-separated, or ranges like 1..10
            IFS=',' read -r -a raw_ids <<< "$2"
            ROBOT_IDS=()
            for item in "${raw_ids[@]}"; do
                # Handle space-separated items if present
                for val in $item; do
                    if [[ "$val" =~ ^([0-9]+)\.\.([0-9]+)$ ]]; then
                        start="${BASH_REMATCH[1]}"
                        end="${BASH_REMATCH[2]}"
                        ROBOT_IDS+=($(seq "$start" "$end"))
                    elif [[ "$val" =~ ^[0-9]+$ ]]; then
                        ROBOT_IDS+=("$val")
                    fi
                done
            done
            shift 2
            ;;
        -p|--hub-name-prefix|-HubNamePrefix)
            HUB_NAME_PREFIX="$2"
            shift 2
            ;;
        --sequential|-Sequential)
            SEQUENTIAL=true
            shift
            ;;
        -h|--help)
            usage
            ;;
        *)
            echo -e "${RED}[ERROR] Unknown option: $1${RESET}" >&2
            usage
            ;;
    esac
done

# Ensure venv exists / is synced via uv before deploying
if [[ -f "$SCRIPT_DIR/venv.sh" ]]; then
    bash "$SCRIPT_DIR/venv.sh"
else
    # Find uv
    UV_BIN="$(command -v uv || true)"
    if [[ -z "$UV_BIN" ]]; then
        for cand in "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
            if [[ -x "$cand" ]]; then
                UV_BIN="$cand"
                break
            fi
        done
    fi

    if [[ -z "$UV_BIN" ]]; then
        echo -e "${RED}[ERROR] 'uv' is not installed or not on PATH.${RESET}" >&2
        echo -e "${YELLOW}Please install uv first: curl -LsSf https://astral.sh/uv/install.sh | sh${RESET}" >&2
        exit 1
    fi

    (cd "$SCRIPT_DIR" && "$UV_BIN" sync)
fi

# Locate virtual environment binaries (supporting both POSIX bin/ and Windows Scripts/)
VENV_DIR="$SCRIPT_DIR/.venv"
if [[ -d "$VENV_DIR/bin" ]]; then
    VENV_PYTHON="$VENV_DIR/bin/python"
    PYBRICKSDEV_EXE="$VENV_DIR/bin/pybricksdev"
elif [[ -d "$VENV_DIR/Scripts" ]]; then
    VENV_PYTHON="$VENV_DIR/Scripts/python.exe"
    PYBRICKSDEV_EXE="$VENV_DIR/Scripts/pybricksdev.exe"
else
    VENV_PYTHON="$VENV_DIR/bin/python"
    PYBRICKSDEV_EXE="$VENV_DIR/bin/pybricksdev"
fi

if [[ ! -x "$PYBRICKSDEV_EXE" && ! -f "$PYBRICKSDEV_EXE" ]]; then
    echo -e "${RED}[ERROR] 'pybricksdev' not found at '$PYBRICKSDEV_EXE'.${RESET}" >&2
    exit 1
fi

# Sync config.toml -> src/shared/generated_config.py so hubs receive latest settings
if ! (cd "$SCRIPT_DIR" && "$VENV_PYTHON" -m host.config_sync); then
    echo -e "${RED}[ERROR] Failed to sync config.toml for hub deployment.${RESET}" >&2
    exit 1
fi

ACTIVE_SCENARIO="$(cd "$SCRIPT_DIR" && "$VENV_PYTHON" -m host.config_sync --print-scenario)"
DEPLOY_MODE="Parallel"
if [[ "$SEQUENTIAL" == true ]]; then
    DEPLOY_MODE="Sequential"
fi

TOTAL_ROBOTS=${#ROBOT_IDS[@]}

echo -e "\n${CYAN}=====================================================${RESET}"
echo -e "${CYAN} Deploying '${SCRIPT_PATH}' to ${TOTAL_ROBOTS} Pybricks Hubs (${DEPLOY_MODE})${RESET}"
echo -e "${YELLOW} Active Scenario : ${ACTIVE_SCENARIO}${RESET}"
echo -e "${CYAN}=====================================================${RESET}"

SUCCESS=()
FAILED=()

if [[ "$SEQUENTIAL" == true ]]; then
    index=0
    for id in "${ROBOT_IDS[@]}"; do
        index=$((index + 1))
        hub_name="${HUB_NAME_PREFIX}${id}"
        echo -e "\n${CYAN}[${index}/${TOTAL_ROBOTS}] Connecting to '${hub_name}' over BLE...${RESET}"

        # --no-wait uploads the script to the hub, starts it (entering Standby mode),
        # and immediately disconnects so we can move on to the next robot.
        if "$PYBRICKSDEV_EXE" run ble --name "$hub_name" --no-wait "$SCRIPT_PATH"; then
            echo -e "${GREEN}  [OK] '${hub_name}' updated and running in Standby!${RESET}"
            SUCCESS+=("$hub_name")
        else
            echo -e "${RED}  [FAIL] Could not deploy to '${hub_name}' (is the hub turned on and not connected to the browser?)${RESET}"
            FAILED+=("$hub_name")
        fi
    done
else
    TMP_DIR="$(mktemp -d)"
    PIDS=()
    LOG_FILES=()

    cleanup() {
        for pid in "${PIDS[@]:-}"; do
            if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
                kill "$pid" 2>/dev/null || true
            fi
        done
        if [[ -n "${TMP_DIR:-}" && -d "$TMP_DIR" ]]; then
            rm -rf "$TMP_DIR"
        fi
    }
    trap cleanup EXIT

    echo -e "\n${CYAN}Starting parallel BLE deployments for ${TOTAL_ROBOTS} hubs...${RESET}"

    for i in "${!ROBOT_IDS[@]}"; do
        id="${ROBOT_IDS[$i]}"
        hub_name="${HUB_NAME_PREFIX}${id}"
        log_file="${TMP_DIR}/robot_${i}_${id}.log"
        LOG_FILES+=("$log_file")

        # --no-wait uploads the script to the hub, starts it (entering Standby mode),
        # and immediately disconnects so all hubs can be deployed concurrently.
        "$PYBRICKSDEV_EXE" run ble --name "$hub_name" --no-wait "$SCRIPT_PATH" >"$log_file" 2>&1 &
        PIDS+=("$!")
    done

    for i in "${!ROBOT_IDS[@]}"; do
        id="${ROBOT_IDS[$i]}"
        hub_name="${HUB_NAME_PREFIX}${id}"
        pid="${PIDS[$i]}"
        log_file="${LOG_FILES[$i]}"

        exit_code=0
        wait "$pid" || exit_code=$?

        echo -e "\n${CYAN}[${id}/${TOTAL_ROBOTS}] Connecting to '${hub_name}' over BLE...${RESET}"
        if [[ -s "$log_file" ]]; then
            cat "$log_file"
        fi

        if [[ $exit_code -eq 0 ]]; then
            echo -e "${GREEN}  [OK] '${hub_name}' updated and running in Standby!${RESET}"
            SUCCESS+=("$hub_name")
        else
            echo -e "${RED}  [FAIL] Could not deploy to '${hub_name}' (is the hub turned on and not connected to the browser?)${RESET}"
            FAILED+=("$hub_name")
        fi
    done

    PIDS=()
fi

# Format join helper
join_by() {
    local d=$1; shift; echo -n "$1"; shift; printf "%s" "${@/#/$d}";
}

echo -e "\n${CYAN}=====================================================${RESET}"
echo -e "${CYAN} Deployment Summary${RESET}"
echo -e "${CYAN}=====================================================${RESET}"

if [[ ${#SUCCESS[@]} -gt 0 ]]; then
    echo -e "${GREEN}Succeeded (${#SUCCESS[@]}): $(join_by ', ' "${SUCCESS[@]}")${RESET}"
else
    echo -e "${GREEN}Succeeded (0): ${RESET}"
fi

if [[ ${#FAILED[@]} -gt 0 ]]; then
    echo -e "${RED}Failed    (${#FAILED[@]}): $(join_by ', ' "${FAILED[@]}")${RESET}"
    echo -e "\n${YELLOW}Tip: To retry only failed robots, run:${RESET}"

    retry_ids=()
    for f in "${FAILED[@]}"; do
        retry_ids+=("${f#"${HUB_NAME_PREFIX}"}")
    done
    retry_str=$(join_by ',' "${retry_ids[@]}")
    if [[ "$SEQUENTIAL" == true ]]; then
        echo -e "${YELLOW}  ./deploy.sh --sequential --robot-ids $retry_str${RESET}"
    else
        echo -e "${YELLOW}  ./deploy.sh --robot-ids $retry_str${RESET}"
    fi
fi
