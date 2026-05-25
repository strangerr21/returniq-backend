#!/bin/bash

###############################################################################
# Microsoft Agentic Backend - Start Script
# Starts Microsoft Agentic Backend Supervisor service with improved checks and logging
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
        print_error "Supervisor is not installed or not available"
        exit 1
    fi
}

check_postgres() {
    if ! nc -z localhost 5432 2>/dev/null; then
        print_warning "PostgreSQL is not running on localhost:5432. API persistence will be unavailable."
    else
        print_info "PostgreSQL detected on localhost:5432"
    fi
}

# =========================
# Start service
# =========================
start_services() {
    print_info "Starting Return-IQ Agentic Backend service..."

    status=$(supervisorctl status "$SUPERVISOR_SERVICE" 2>/dev/null | awk '{print $2}')

    if [[ "$status" == "RUNNING" ]]; then
        print_warning "Service is already running"
    else
        print_info "Starting service via Supervisor..."
        supervisorctl start "$SUPERVISOR_SERVICE"
        sleep 2

        # Re-check status
        status=$(supervisorctl status "$SUPERVISOR_SERVICE" 2>/dev/null | awk '{print $2}')
        if [[ "$status" != "RUNNING" ]]; then
            print_error "Service failed to start. Showing last 20 lines of error log..."
            tail -n 20 "$LOG_DIR/api-error.log"
            exit 1
        fi
    fi

    echo ""
    print_info "Service Status:"
    supervisorctl status "$SUPERVISOR_SERVICE"

    echo ""
    print_info "Last 20 lines of API error log:"
    tail -n 20 "$LOG_DIR/api-error.log"

    echo ""
    print_info "Service started successfully"
    echo "API URL : http://127.0.0.1:$API_PORT"
    echo "Access logs    : tail -f $LOG_DIR/api-access.log"
    echo "Error logs     : tail -f $LOG_DIR/api-error.log"
}

# =========================
# Main
# =========================
main() {
    check_root
    check_supervisor
    check_postgres
    start_services
}

main
