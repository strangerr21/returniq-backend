#!/bin/bash

###############################################################################
# Return iq Agentic Backend - Status Script
# Displays status, logs, and health of return_iq Agentic Backend services
###############################################################################

set -Eeuo pipefail

# =========================
# Color codes
# =========================
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

# =========================
# Configuration
# =========================
SUPERVISOR_SERVICE="return-iq-agentic-api"
LOG_DIR="/home/ubuntu/projects/hackathon/return-iq/backend/logs"
API_URL="http://127.0.0.1:8080"
MAX_PRODUCTS=10

# =========================
# Helper functions
# =========================
print_info()    { echo -e "${GREEN}[INFO]${NC} $1"; }
print_warning() { echo -e "${YELLOW}[WARN]${NC} $1"; }
print_error()   { echo -e "${RED}[ERROR]${NC} $1"; }
print_header()  { echo -e "${BLUE}=========================================${NC}\n$1\n${BLUE}=========================================${NC}"; }

# =========================
# Supervisor check
# =========================
check_supervisor() {
    if ! command -v supervisorctl >/dev/null 2>&1; then
        print_error "Supervisor is not installed"
        return 1
    fi

    status=$(supervisorctl status "$SUPERVISOR_SERVICE" 2>/dev/null | awk '{print $2}')
    if [[ "$status" == "RUNNING" ]]; then
        print_info "Supervisor service '$SUPERVISOR_SERVICE' is RUNNING"
    else
        print_error "Supervisor service '$SUPERVISOR_SERVICE' is NOT running"
    fi
}

# =========================
# API health & sample fetch
# =========================
check_api_health() {
    print_header "API Health Check"

    if ! command -v curl >/dev/null 2>&1; then
        print_warning "curl not installed, skipping API check"
        return
    fi

    http_code=$(curl -s -o /tmp/_status_body.json -w "%{http_code}" \
        --connect-timeout 5 --max-time 5 \
        "$API_URL/health" || echo "000")

    if [[ "$http_code" == "200" ]]; then
        body=$(cat /tmp/_status_body.json 2>/dev/null || echo "")
        print_info "API healthy (HTTP 200): $body"
    else
        print_error "API unhealthy (HTTP $http_code) — endpoint: $API_URL/health"
    fi
}

# =========================
# Display recent logs
# =========================
display_logs() {
    print_header "Recent Logs (Last 10 lines)"

    if [[ -d "$LOG_DIR" ]]; then
        [[ -f "$LOG_DIR/api-access.log" ]] && {
            echo -e "${GREEN}API Access Log:${NC}"
            tail -n 10 "$LOG_DIR/api-access.log"
            echo ""
        }

        [[ -f "$LOG_DIR/api-error.log" ]] && {
            echo -e "${RED}API Error Log:${NC}"
            tail -n 10 "$LOG_DIR/api-error.log"
            echo ""
        }
    else
        print_warning "Log directory not found: $LOG_DIR"
    fi
}

# =========================
# Display backend processes
# =========================
display_resources() {
    print_header "Backend Process Resources"

    if command -v ps >/dev/null 2>&1; then
        ps aux | grep -E "(gunicorn|python)" | grep -v grep || print_warning "No Python/Gunicorn processes found"
    fi
}

# =========================
# Main
# =========================
main() {
    check_supervisor
    echo ""
    check_api_health
    echo ""
    display_logs
    echo ""
    display_resources
    echo ""
    print_info "Live logs: tail -f $LOG_DIR/api-access.log"
    echo ""
}

main
