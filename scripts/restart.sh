#!/bin/bash

###############################################################################
# Return IQ - Restart Script
# Restarts VTO Backend Supervisor services
###############################################################################

set -Eeuo pipefail

# =========================
# Color codes
# =========================
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

# =========================
# Configuration
# =========================
APP_NAME="return_iq_agentic_backend_app"
SUPERVISOR_SERVICE="return-iq-agentic-api"
LOG_DIR="/home/ubuntu/projects/hackathon/return-iq/backend/logs"
API_PORT=8080

# =========================
# Helper functions
# =========================
print_info()    { echo -e "${GREEN}[INFO]${NC} $1"; }
print_warning() { echo -e "${YELLOW}[WARN]${NC} $1"; }
print_error()   { echo -e "${RED}[ERROR]${NC} $1"; }

# =========================
# Checks
# =========================
check_root() {
    if [[ $EUID -ne 0 ]]; then
        print_error "This script must be run with sudo"
        exit 1
    fi
}

check_supervisor() {
    if ! command -v supervisorctl >/dev/null 2>&1; then
        print_error "Supervisor is not installed or not in PATH"
        exit 1
    fi
}

# =========================
# Restart services
# =========================
# Restart services
# =========================
restart_services() {
    print_info "Restarting Return-IQ Agentic Backend services..."

    if supervisorctl status "$SUPERVISOR_SERVICE" >/dev/null 2>&1; then
        supervisorctl restart "$SUPERVISOR_SERVICE"
    else
        print_warning "Service not found, starting instead"
        supervisorctl start "$SUPERVISOR_SERVICE"
    fi

    sleep 2

    echo ""
    print_info "Service Status:"
    supervisorctl status "$SUPERVISOR_SERVICE"

    echo ""
    print_info "Restart completed successfully"
    echo "API URL : http://localhost:$API_PORT"
    echo "Logs    : tail -f $LOG_DIR/api-access.log"
}

# =========================
# Main
# =========================
main() {
    check_root
    check_supervisor
    restart_services
}

main
