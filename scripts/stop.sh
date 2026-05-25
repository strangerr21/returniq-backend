#!/bin/bash

###############################################################################
# Return IQ Agentic Backend - Stop Script
# Stops Return IQ Agentic Backend Supervisor service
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
        print_error "Supervisor is not installed or not available"
        exit 1
    fi
}

# =========================
# Stop service
# =========================
stop_services() {
    print_info "Stopping Return IQ Agentic Backend service..."

    status=$(supervisorctl status "$SUPERVISOR_SERVICE" 2>/dev/null | awk '{print $2}')

    if [[ "$status" == "STOPPED" ]]; then
        print_warning "Service is already stopped"
    else
        supervisorctl stop "$SUPERVISOR_SERVICE"
    fi

    sleep 2

    echo ""
    print_info "Service Status:"
    supervisorctl status "$SUPERVISOR_SERVICE"

    echo ""
    print_info "Service stopped successfully"
}

# =========================
# Main
# =========================
main() {
    check_root
    check_supervisor
    stop_services
}

main
